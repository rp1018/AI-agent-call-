import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rp_call/core/network/api_models.dart';
import 'package:rp_call/core/storage/secure_storage_service.dart';
import 'package:rp_call/features/call_state/call_controller.dart';
import 'package:rp_call/services/api_service.dart';
import 'package:rp_call/services/livekit_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

class InMemorySecureStore implements KeyValueSecureStore {
  final Map<String, String> _data = {
    'rp_call_backend_url': 'http://127.0.0.1:8000',
    'rp_call_api_auth_token': 'test-token',
    'rp_call_user_id': 'rp-owner',
    'rp_call_device_id': 'pixel-test',
    'rp_call_device_name': 'Pixel Test',
  };

  @override
  Future<String?> read(String key) async => _data[key];

  @override
  Future<void> write(String key, String value) async => _data[key] = value;

  @override
  Future<void> delete(String key) async => _data.remove(key);
}

class FakeVoiceService implements VoiceTransportService {
  LiveKitVoiceState _state = const LiveKitVoiceState();
  final _stateCtrl = StreamController<LiveKitVoiceState>.broadcast();
  final _dataCtrl = StreamController<Map<String, dynamic>>.broadcast();
  final List<Map<String, dynamic>> sentCommands = [];
  bool disconnected = false;

  @override
  LiveKitVoiceState get state => _state;

  @override
  Stream<LiveKitVoiceState> get stateStream => _stateCtrl.stream;

  @override
  Stream<Map<String, dynamic>> get dataEventStream => _dataCtrl.stream;

  void emitState(LiveKitVoiceState next) {
    _state = next;
    _stateCtrl.add(next);
  }

  void emitData(Map<String, dynamic> event) {
    _dataCtrl.add(event);
  }

  @override
  Future<void> connect(JoinCallResponse join) async {
    disconnected = false;
    emitState(const LiveKitVoiceState(
      phase: VoiceConnectionPhase.connected,
      agentPresent: true,
      agentIdentity: 'antigravity-1',
    ));
  }

  @override
  Future<void> sendDataCommand(Map<String, dynamic> payload) async {
    sentCommands.add(payload);
  }

  @override
  Future<void> toggleMute() async {
    emitState(_state.copyWith(isMuted: !_state.isMuted));
  }

  @override
  Future<void> toggleSpeaker() async {
    emitState(_state.copyWith(isSpeakerOn: !_state.isSpeakerOn));
  }

  @override
  Future<void> disconnect() async {
    disconnected = true;
    emitState(const LiveKitVoiceState(phase: VoiceConnectionPhase.idle));
  }

  @override
  void dispose() {
    _stateCtrl.close();
    _dataCtrl.close();
  }
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test('LiveKitService parses rp_call data-channel agent_state and events', () async {
    final lk = LiveKitService();
    final events = <Map<String, dynamic>>[];
    final sub = lk.dataEventStream.listen(events.add);

    lk.handleRawDataBytes(
      utf8.encode(jsonEncode({'type': 'agent_state', 'state': 'speaking'})),
    );
    await Future<void>.delayed(Duration.zero);

    expect(lk.state.agentVoiceState, AgentVoiceState.speaking);
    expect(events.length, 1);

    await sub.cancel();
    lk.dispose();
  });

  test('CallController manages full call, transcripts, approvals, reconnect, and cleanup', () async {
    final fakeVoice = FakeVoiceService();
    final mockHttp = MockClient((request) async {
      if (request.url.path == '/health') {
        return http.Response(
          jsonEncode({
            'status': 'ok',
            'bridge_online': true,
            'antigravity_ready': true,
            'active_calls': 0,
          }),
          200,
        );
      }
      if (request.url.path == '/api/bridge/status') {
        return http.Response(jsonEncode([]), 200);
      }
      if (request.url.path == '/api/calls/start') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-abc',
            'room_name': 'rp-call-abc',
            'livekit_url': 'wss://lk.example.com',
            'access_token': 'short-jwt',
            'participant_identity': 'android-pixel-test',
            'bridge_online': true,
          }),
          200,
        );
      }
      if (request.url.path == '/api/calls/call-abc') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-abc',
            'user_id': 'rp-owner',
            'device_id': 'pixel-test',
            'bridge_id': 'win-pc-primary',
            'room_name': 'rp-call-abc',
            'status': 'active',
            'created_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      if (request.url.path == '/api/approvals/appr-99/decide') {
        return http.Response(
          jsonEncode({
            'approval_id': 'appr-99',
            'call_id': 'call-abc',
            'bridge_id': 'win-pc-primary',
            'tool_name': 'write_file',
            'title': 'Write notes.txt',
            'kind': 'edit',
            'status': 'approved',
            'selected_option_id': 'allow',
            'created_at': '2026-12-10T12:00:00Z',
            'expires_at': '2026-12-10T12:01:30Z',
          }),
          200,
        );
      }
      if (request.url.path == '/api/calls/call-abc/end') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-abc',
            'user_id': 'rp-owner',
            'device_id': 'pixel-test',
            'bridge_id': 'win-pc-primary',
            'room_name': 'rp-call-abc',
            'status': 'ended',
            'created_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      return http.Response('[]', 200);
    });

    final container = ProviderContainer(
      overrides: [
        secureStorageProvider
            .overrideWithValue(SecureStorageService(store: InMemorySecureStore())),
        apiServiceProvider.overrideWithValue(ApiService(client: mockHttp)),
        liveKitServiceProvider.overrideWithValue(fakeVoice),
      ],
    );
    addTearDown(container.dispose);

    final ctrl = container.read(appControllerProvider.notifier);
    await ctrl.bootstrap(checkMic: false);
    expect(container.read(appControllerProvider).bridgeOnline, isTrue);

    await ctrl.startCall();
    expect(container.read(appControllerProvider).routePhase, AppRoutePhase.activeCall);
    expect(container.read(appControllerProvider).voiceState.phase, VoiceConnectionPhase.connected);

    // Simulate transcript, task progress, approval request, and reconnect
    fakeVoice.emitData({'type': 'transcript', 'speaker': 'user', 'text': 'Check errors', 'is_final': true});
    fakeVoice.emitData({'type': 'transcript', 'speaker': 'agent', 'text': 'Checking ', 'is_final': false});
    fakeVoice.emitData({'type': 'transcript', 'speaker': 'agent', 'text': 'now.', 'is_final': false});
    fakeVoice.emitData({'type': 'task_progress', 'tool_call_id': 't1', 'title': 'Read main.dart', 'kind': 'read', 'status': 'completed'});
    fakeVoice.emitData({
      'type': 'approval_request',
      'approval_id': 'appr-99',
      'call_id': 'call-abc',
      'tool_name': 'write_file',
      'title': 'Write notes.txt',
      'kind': 'edit',
    });
    fakeVoice.emitState(const LiveKitVoiceState(phase: VoiceConnectionPhase.reconnecting));
    await Future<void>.delayed(Duration.zero);

    var state = container.read(appControllerProvider);
    expect(state.transcripts.length, 2);
    expect(state.transcripts[1].text, 'Checking now.');
    expect(state.taskProgress.length, 1);
    expect(state.pendingApprovals.length, 1);
    expect(state.voiceState.phase, VoiceConnectionPhase.reconnecting);

    // Approve request
    await ctrl.decideApproval(approvalId: 'appr-99', decision: 'approve');
    state = container.read(appControllerProvider);
    expect(state.pendingApprovals, isEmpty);
    expect(state.approvals.first.status, ApprovalStatus.approved);

    // Simulate approval_resolved data-channel update (e.g., expired or cancelled)
    fakeVoice.emitData({
      'type': 'approval_request',
      'approval_id': 'appr-100',
      'call_id': 'call-abc',
      'tool_name': 'run_command',
      'title': 'Run tests',
      'kind': 'execute',
      'raw_input': {'CommandLine': 'pytest -v'},
    });
    await Future<void>.delayed(Duration.zero);
    expect(container.read(appControllerProvider).pendingApprovals.length, 1);
    fakeVoice.emitData({
      'type': 'approval_resolved',
      'approval_id': 'appr-100',
      'status': 'cancelled',
    });
    await Future<void>.delayed(Duration.zero);
    expect(container.read(appControllerProvider).pendingApprovals, isEmpty);

    // End call and verify cleanup
    await ctrl.endActiveCall();
    state = container.read(appControllerProvider);
    expect(state.routePhase, AppRoutePhase.home);
    expect(fakeVoice.disconnected, isTrue);
    expect(state.history.first.status, CallStatus.ended);

    fakeVoice.dispose();
  });
}
