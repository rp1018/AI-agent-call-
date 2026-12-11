import 'dart:async';
import 'dart:convert';

import 'package:livekit_client/livekit_client.dart';
import 'package:permission_handler/permission_handler.dart';

import '../core/errors/app_exception.dart';
import '../core/network/api_models.dart';

const rpCallDataTopic = 'rp_call';

enum VoiceConnectionPhase {
  idle,
  connecting,
  connected,
  reconnecting,
  disconnected,
}

class LiveKitVoiceState {
  final VoiceConnectionPhase phase;
  final bool isMuted;
  final bool isSpeakerOn;
  final bool agentPresent;
  final String? agentIdentity;
  final AgentVoiceState agentVoiceState;
  final String? errorMessage;

  const LiveKitVoiceState({
    this.phase = VoiceConnectionPhase.idle,
    this.isMuted = false,
    this.isSpeakerOn = true,
    this.agentPresent = false,
    this.agentIdentity,
    this.agentVoiceState = AgentVoiceState.idle,
    this.errorMessage,
  });

  LiveKitVoiceState copyWith({
    VoiceConnectionPhase? phase,
    bool? isMuted,
    bool? isSpeakerOn,
    bool? agentPresent,
    String? agentIdentity,
    AgentVoiceState? agentVoiceState,
    String? errorMessage,
  }) {
    return LiveKitVoiceState(
      phase: phase ?? this.phase,
      isMuted: isMuted ?? this.isMuted,
      isSpeakerOn: isSpeakerOn ?? this.isSpeakerOn,
      agentPresent: agentPresent ?? this.agentPresent,
      agentIdentity: agentIdentity ?? this.agentIdentity,
      agentVoiceState: agentVoiceState ?? this.agentVoiceState,
      errorMessage: errorMessage,
    );
  }
}

abstract class VoiceTransportService {
  LiveKitVoiceState get state;
  Stream<LiveKitVoiceState> get stateStream;
  Stream<Map<String, dynamic>> get dataEventStream;

  Future<void> connect(JoinCallResponse join);
  Future<void> sendDataCommand(Map<String, dynamic> payload);
  Future<void> toggleMute();
  Future<void> toggleSpeaker();
  Future<void> disconnect();
  void dispose();
}

class LiveKitService implements VoiceTransportService {
  Room? _room;
  EventsListener<RoomEvent>? _listener;
  LiveKitVoiceState _state = const LiveKitVoiceState();
  final _stateController = StreamController<LiveKitVoiceState>.broadcast();
  final _dataController = StreamController<Map<String, dynamic>>.broadcast();

  @override
  LiveKitVoiceState get state => _state;

  @override
  Stream<LiveKitVoiceState> get stateStream => _stateController.stream;

  @override
  Stream<Map<String, dynamic>> get dataEventStream => _dataController.stream;

  void _emit(LiveKitVoiceState next) {
    _state = next;
    if (!_stateController.isClosed) {
      _stateController.add(next);
    }
  }

  @override
  Future<void> connect(JoinCallResponse join) async {
    final micStatus = await Permission.microphone.request();
    if (!micStatus.isGranted) {
      throw const AppException(
        code: 'mic_permission_denied',
        message: 'Microphone permission is required to call Antigravity.',
      );
    }

    await Permission.bluetoothConnect.request();
    await disconnect();

    _emit(const LiveKitVoiceState(
      phase: VoiceConnectionPhase.connecting,
      isMuted: false,
      isSpeakerOn: true,
      agentPresent: false,
      agentVoiceState: AgentVoiceState.idle,
    ));

    final room = Room(
      roomOptions: const RoomOptions(
        adaptiveStream: true,
        dynacast: true,
        defaultAudioPublishOptions: AudioPublishOptions(dtx: true),
      ),
    );

    _room = room;
    _listener = room.createListener();
    _setupListeners(room);

    try {
      await room.connect(join.livekitUrl, join.accessToken);
      await room.localParticipant?.setMicrophoneEnabled(true);
      await Hardware.instance.setSpeakerphoneOn(true);

      final agent = _findRemoteAgent(room);
      _emit(_state.copyWith(
        phase: VoiceConnectionPhase.connected,
        isMuted: !(room.localParticipant?.isMicrophoneEnabled() ?? true),
        isSpeakerOn: true,
        agentPresent: agent != null,
        agentIdentity: agent?.identity,
      ));
    } catch (e) {
      await disconnect();
      throw AppException(
        code: 'livekit_connect_failed',
        message: 'Failed to connect to LiveKit room: $e',
      );
    }
  }

  void _setupListeners(Room room) {
    _listener
      ?..on<RoomReconnectingEvent>((_) {
        _emit(_state.copyWith(phase: VoiceConnectionPhase.reconnecting));
      })
      ..on<RoomReconnectedEvent>((_) {
        _emit(_state.copyWith(phase: VoiceConnectionPhase.connected));
      })
      ..on<RoomDisconnectedEvent>((event) {
        _emit(_state.copyWith(
          phase: VoiceConnectionPhase.disconnected,
          agentPresent: false,
          agentVoiceState: AgentVoiceState.idle,
          errorMessage: event.reason?.name,
        ));
      })
      ..on<ParticipantConnectedEvent>((event) {
        _emit(_state.copyWith(
          agentPresent: true,
          agentIdentity: event.participant.identity,
        ));
      })
      ..on<ParticipantDisconnectedEvent>((_) {
        final remaining = _findRemoteAgent(room);
        _emit(_state.copyWith(
          agentPresent: remaining != null,
          agentIdentity: remaining?.identity,
          agentVoiceState: remaining != null
              ? _state.agentVoiceState
              : AgentVoiceState.idle,
        ));
      })
      ..on<TrackSubscribedEvent>((event) {
        if (event.track is RemoteAudioTrack) {
          _emit(_state.copyWith(
            agentPresent: true,
            agentIdentity: event.participant.identity,
          ));
        }
      })
      ..on<DataReceivedEvent>((event) {
        if (event.topic != rpCallDataTopic) return;
        handleRawDataBytes(event.data);
      });
  }

  /// Exposed for deterministic unit testing of `rp_call` data-channel parsing.
  void handleRawDataBytes(List<int> bytes) {
    try {
      final decoded = jsonDecode(utf8.decode(bytes));
      if (decoded is! Map<String, dynamic>) return;

      final type = decoded['type']?.toString();
      if (type == 'agent_state') {
        final nextVoice =
            AgentVoiceState.fromRaw(decoded['state']?.toString());
        _emit(_state.copyWith(agentVoiceState: nextVoice));
      }
      if (!_dataController.isClosed) {
        _dataController.add(decoded);
      }
    } catch (_) {}
  }

  RemoteParticipant? _findRemoteAgent(Room room) {
    if (room.remoteParticipants.isEmpty) return null;
    return room.remoteParticipants.values.first;
  }

  @override
  Future<void> sendDataCommand(Map<String, dynamic> payload) async {
    final participant = _room?.localParticipant;
    if (participant == null) return;
    final bytes = utf8.encode(jsonEncode(payload));
    await participant.publishData(
      bytes,
      reliable: true,
      topic: rpCallDataTopic,
    );
  }

  @override
  Future<void> toggleMute() async {
    final participant = _room?.localParticipant;
    if (participant == null) return;
    final nextMuted = !_state.isMuted;
    await participant.setMicrophoneEnabled(!nextMuted);
    _emit(_state.copyWith(isMuted: nextMuted));
  }

  @override
  Future<void> toggleSpeaker() async {
    final nextSpeaker = !_state.isSpeakerOn;
    await Hardware.instance.setSpeakerphoneOn(nextSpeaker);
    _emit(_state.copyWith(isSpeakerOn: nextSpeaker));
  }

  @override
  Future<void> disconnect() async {
    await _listener?.dispose();
    _listener = null;
    if (_room != null) {
      try {
        await _room!.localParticipant?.setMicrophoneEnabled(false);
      } catch (_) {}
      try {
        await _room!.disconnect();
      } catch (_) {}
      try {
        await _room!.dispose();
      } catch (_) {}
      _room = null;
    }
    _emit(const LiveKitVoiceState(phase: VoiceConnectionPhase.idle));
  }

  @override
  void dispose() {
    _listener?.dispose();
    _stateController.close();
    _dataController.close();
  }
}
