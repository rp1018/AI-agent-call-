import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:uuid/uuid.dart';

import '../../core/config/app_config.dart';
import '../../core/errors/app_exception.dart';
import '../../core/network/api_models.dart';
import '../../core/storage/call_history_store.dart';
import '../../core/storage/secure_storage_service.dart';
import '../../services/api_service.dart';
import '../../services/firebase_service.dart';
import '../../services/livekit_service.dart';
import '../../services/notification_service.dart';

enum AppRoutePhase { loading, home, incomingCall, activeCall }

class AppState {
  final AppRoutePhase routePhase;
  final AppConfig? config;
  final bool backendHealthy;
  final bool bridgeOnline;
  final bool antigravityReady;
  final List<BridgeStatusRecord> bridges;
  final bool micGranted;
  final bool firebaseReady;
  final String? fcmToken;
  final bool isBusy;
  final String? statusBanner;
  final String? errorBanner;
  final IncomingCallPayload? incomingCall;
  final JoinCallResponse? activeJoin;
  final CallSession? activeSession;
  final LiveKitVoiceState voiceState;
  final int callDurationSeconds;
  final List<TranscriptEntry> transcripts;
  final List<TaskProgressItem> taskProgress;
  final List<ApprovalRequestRecord> approvals;
  final Set<String> approvalInFlightIds;
  final List<CallHistoryEntry> history;

  const AppState({
    this.routePhase = AppRoutePhase.loading,
    this.config,
    this.backendHealthy = false,
    this.bridgeOnline = false,
    this.antigravityReady = false,
    this.bridges = const [],
    this.micGranted = false,
    this.firebaseReady = false,
    this.fcmToken,
    this.isBusy = false,
    this.statusBanner,
    this.errorBanner,
    this.incomingCall,
    this.activeJoin,
    this.activeSession,
    this.voiceState = const LiveKitVoiceState(),
    this.callDurationSeconds = 0,
    this.transcripts = const [],
    this.taskProgress = const [],
    this.approvals = const [],
    this.approvalInFlightIds = const {},
    this.history = const [],
  });

  List<ApprovalRequestRecord> get pendingApprovals =>
      approvals.where((a) => a.status == ApprovalStatus.pending).toList();

  AppState copyWith({
    AppRoutePhase? routePhase,
    AppConfig? config,
    bool? backendHealthy,
    bool? bridgeOnline,
    bool? antigravityReady,
    List<BridgeStatusRecord>? bridges,
    bool? micGranted,
    bool? firebaseReady,
    String? fcmToken,
    bool? isBusy,
    String? statusBanner,
    bool clearStatusBanner = false,
    String? errorBanner,
    bool clearErrorBanner = false,
    IncomingCallPayload? incomingCall,
    bool clearIncomingCall = false,
    JoinCallResponse? activeJoin,
    bool clearActiveJoin = false,
    CallSession? activeSession,
    bool clearActiveSession = false,
    LiveKitVoiceState? voiceState,
    int? callDurationSeconds,
    List<TranscriptEntry>? transcripts,
    List<TaskProgressItem>? taskProgress,
    List<ApprovalRequestRecord>? approvals,
    Set<String>? approvalInFlightIds,
    List<CallHistoryEntry>? history,
  }) {
    return AppState(
      routePhase: routePhase ?? this.routePhase,
      config: config ?? this.config,
      backendHealthy: backendHealthy ?? this.backendHealthy,
      bridgeOnline: bridgeOnline ?? this.bridgeOnline,
      antigravityReady: antigravityReady ?? this.antigravityReady,
      bridges: bridges ?? this.bridges,
      micGranted: micGranted ?? this.micGranted,
      firebaseReady: firebaseReady ?? this.firebaseReady,
      fcmToken: fcmToken ?? this.fcmToken,
      isBusy: isBusy ?? this.isBusy,
      statusBanner: clearStatusBanner
          ? null
          : (statusBanner ?? this.statusBanner),
      errorBanner: clearErrorBanner ? null : (errorBanner ?? this.errorBanner),
      incomingCall: clearIncomingCall
          ? null
          : (incomingCall ?? this.incomingCall),
      activeJoin: clearActiveJoin ? null : (activeJoin ?? this.activeJoin),
      activeSession: clearActiveSession
          ? null
          : (activeSession ?? this.activeSession),
      voiceState: voiceState ?? this.voiceState,
      callDurationSeconds: callDurationSeconds ?? this.callDurationSeconds,
      transcripts: transcripts ?? this.transcripts,
      taskProgress: taskProgress ?? this.taskProgress,
      approvals: approvals ?? this.approvals,
      approvalInFlightIds: approvalInFlightIds ?? this.approvalInFlightIds,
      history: history ?? this.history,
    );
  }
}

final secureStorageProvider = Provider((_) => SecureStorageService());
final apiServiceProvider = Provider((_) => ApiService());
final liveKitServiceProvider = Provider<VoiceTransportService>(
  (_) => LiveKitService(),
);
final firebaseServiceProvider = Provider<PushMessagingService>(
  (_) => FirebaseService(),
);
final notificationServiceProvider = Provider((_) => NotificationService());
final callHistoryStoreProvider = Provider((_) => CallHistoryStore());

final appControllerProvider = NotifierProvider<AppController, AppState>(
  AppController.new,
);

class AppController extends Notifier<AppState> {
  final _uuid = const Uuid();
  final Set<String> _handledIncomingCallIds = <String>{};
  Timer? _durationTimer;
  Timer? _approvalPollTimer;
  Timer? _approvalSyncTimer;
  Timer? _clientWsReconnectTimer;
  WebSocket? _clientWs;
  StreamSubscription<dynamic>? _clientWsSub;
  Timer? _incomingExpiryTimer;
  StreamSubscription<LiveKitVoiceState>? _lkStateSub;
  StreamSubscription<Map<String, dynamic>>? _lkDataSub;
  StreamSubscription<IncomingCallPayload>? _fcmCallSub;
  StreamSubscription<String>? _fcmTokenSub;
  StreamSubscription<NotificationActionEvent>? _notifActionSub;
  bool _actionInFlight = false;

  @override
  AppState build() {
    ref.onDispose(() {
      _durationTimer?.cancel();
      _approvalPollTimer?.cancel();
      _approvalSyncTimer?.cancel();
      _clientWsReconnectTimer?.cancel();
      _clientWsSub?.cancel();
      _clientWs?.close();
      _incomingExpiryTimer?.cancel();
      _lkStateSub?.cancel();
      _lkDataSub?.cancel();
      _fcmCallSub?.cancel();
      _fcmTokenSub?.cancel();
      _notifActionSub?.cancel();
    });
    return const AppState();
  }

  Future<void> bootstrap({bool checkMic = true, bool initPush = true}) async {
    final storage = ref.read(secureStorageProvider);
    final historyStore = ref.read(callHistoryStoreProvider);
    final voice = ref.read(liveKitServiceProvider);
    final firebase = ref.read(firebaseServiceProvider);
    final notifications = ref.read(notificationServiceProvider);

    final config = await storage.loadConfig();
    final history = await historyStore.load();
    final micGranted = checkMic ? await _safeCheckMicPermission() : false;

    NotificationActionEvent? launchEvent;
    if (initPush) {
      try {
        launchEvent = await notifications.initialize();
        await notifications.requestPermissions();
      } catch (_) {}
      await firebase.initialize();
    }

    _lkStateSub?.cancel();
    _lkStateSub = voice.stateStream.listen((vs) {
      state = state.copyWith(voiceState: vs);
    });

    _lkDataSub?.cancel();
    _lkDataSub = voice.dataEventStream.listen(_handleDataEvent);

    _fcmCallSub?.cancel();
    _fcmCallSub = firebase.incomingCalls.listen(_handleIncomingCall);

    _fcmTokenSub?.cancel();
    _fcmTokenSub = firebase.tokenRefreshes.listen(_handleFcmTokenRefresh);

    _notifActionSub?.cancel();
    _notifActionSub = notifications.actionStream.listen(
      _handleNotificationAction,
    );

    state = state.copyWith(
      routePhase: AppRoutePhase.home,
      config: config,
      history: history,
      micGranted: micGranted,
      firebaseReady: firebase.isInitialized,
      fcmToken: firebase.currentToken,
    );

    if (config.isConfigured) {
      try {
        await ref
            .read(apiServiceProvider)
            .registerDevice(config: config, fcmToken: firebase.currentToken);
      } catch (_) {}
      await refreshStatus();
      await refreshApprovals();
      _connectClientSocket();
      _approvalSyncTimer?.cancel();
      _approvalSyncTimer = Timer.periodic(const Duration(seconds: 4), (_) {
        refreshApprovals();
      });
    }

    if (launchEvent != null) {
      await _handleNotificationAction(launchEvent);
    }
  }

  Future<bool> _safeCheckMicPermission() async {
    try {
      return await Permission.microphone.isGranted;
    } catch (_) {
      return false;
    }
  }

  Future<void> requestMicPermission() async {
    try {
      final res = await Permission.microphone.request();
      state = state.copyWith(micGranted: res.isGranted);
      if (!res.isGranted) {
        state = state.copyWith(
          errorBanner: 'Microphone permission is required for voice calls.',
        );
      }
    } catch (e) {
      state = state.copyWith(errorBanner: 'Permission check failed: $e');
    }
  }

  Future<void> saveSettings(AppConfig updated) async {
    final storage = ref.read(secureStorageProvider);
    final api = ref.read(apiServiceProvider);

    state = state.copyWith(
      isBusy: true,
      clearErrorBanner: true,
      clearStatusBanner: true,
    );
    try {
      await storage.saveConfig(updated);
      state = state.copyWith(config: updated);

      if (updated.isConfigured) {
        await _clientWsSub?.cancel();
        await _clientWs?.close();
        _clientWs = null;
        final token =
            state.fcmToken ??
            await ref.read(firebaseServiceProvider).refreshFcmToken();
        await api.registerDevice(config: updated, fcmToken: token);
        await refreshStatus();
        await refreshApprovals();
        _connectClientSocket();
        state = state.copyWith(
          isBusy: false,
          fcmToken: token,
          statusBanner: 'Settings saved and device registered.',
        );
      } else {
        state = state.copyWith(isBusy: false);
      }
    } catch (e) {
      state = state.copyWith(isBusy: false, errorBanner: e.toString());
    }
  }

  Future<void> clearCredentials() async {
    final storage = ref.read(secureStorageProvider);
    await storage.clearAuthToken();
    final cfg = state.config;
    if (cfg != null) {
      state = state.copyWith(
        config: cfg.copyWith(apiAuthToken: ''),
        backendHealthy: false,
        bridgeOnline: false,
        antigravityReady: false,
        bridges: const [],
        statusBanner: 'Authentication token cleared.',
      );
    }
  }

  Future<void> refreshStatus() async {
    final cfg = state.config;
    if (cfg == null || !cfg.isConfigured) return;

    final api = ref.read(apiServiceProvider);
    try {
      final health = await api.checkHealth(cfg);
      List<BridgeStatusRecord> bridges = const [];
      try {
        bridges = await api.getBridgeStatus(cfg);
      } on AppException catch (e) {
        if (e.isUnauthorized) rethrow;
      }

      state = state.copyWith(
        backendHealthy: health.status == 'ok',
        bridgeOnline: health.bridgeOnline,
        antigravityReady: health.antigravityReady,
        bridges: bridges,
        clearErrorBanner: true,
      );
    } catch (e) {
      state = state.copyWith(
        backendHealthy: false,
        bridgeOnline: false,
        antigravityReady: false,
        errorBanner: e.toString(),
      );
    }
  }

  Future<void> startCall({String? workspace}) async {
    if (_actionInFlight) return;
    final cfg = state.config;
    if (cfg == null || !cfg.isConfigured) {
      state = state.copyWith(
        errorBanner: 'Configure backend URL and auth token in Settings first.',
      );
      return;
    }

    _actionInFlight = true;
    state = state.copyWith(
      isBusy: true,
      clearErrorBanner: true,
      clearStatusBanner: true,
      transcripts: const [],
      taskProgress: const [],
      approvals: const [],
      callDurationSeconds: 0,
    );

    final api = ref.read(apiServiceProvider);
    final voice = ref.read(liveKitServiceProvider);
    final historyStore = ref.read(callHistoryStoreProvider);

    try {
      final join = await api.startCall(config: cfg, workspace: workspace);
      final session = await api.getCall(config: cfg, callId: join.callId);

      state = state.copyWith(
        routePhase: AppRoutePhase.activeCall,
        activeJoin: join,
        activeSession: session,
        isBusy: false,
      );

      await voice.connect(join);
      final granted = await _safeCheckMicPermission();
      state = state.copyWith(micGranted: granted || true);

      _startCallTimers(cfg, join.callId);

      await historyStore.upsert(
        CallHistoryEntry(
          callId: session.callId,
          bridgeId: session.bridgeId,
          workspace: session.workspace,
          status: CallStatus.active,
          timestamp: session.createdAt,
        ),
      );
      state = state.copyWith(history: await historyStore.load());
    } catch (e) {
      await voice.disconnect();
      _stopCallTimers();
      state = state.copyWith(
        routePhase: AppRoutePhase.home,
        isBusy: false,
        clearActiveJoin: true,
        clearActiveSession: true,
        errorBanner: e.toString(),
      );
    } finally {
      _actionInFlight = false;
    }
  }

  void _startCallTimers(AppConfig cfg, String callId) {
    _durationTimer?.cancel();
    _durationTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      state = state.copyWith(
        callDurationSeconds: state.callDurationSeconds + 1,
      );
    });

    _approvalPollTimer?.cancel();
    _approvalPollTimer = Timer.periodic(const Duration(seconds: 3), (_) async {
      await syncApprovals(cfg, callId);
    });
  }

  void _stopCallTimers() {
    _durationTimer?.cancel();
    _durationTimer = null;
    _approvalPollTimer?.cancel();
    _approvalPollTimer = null;
  }

  Future<void> syncApprovals(AppConfig cfg, String callId) async {
    final api = ref.read(apiServiceProvider);
    try {
      final remote = await api.listApprovals(config: cfg, callId: callId);
      _mergeApprovals(remote);
    } catch (_) {}
  }

  Future<void> refreshApprovals() async {
    final cfg = state.config;
    if (cfg == null || !cfg.isConfigured) return;
    try {
      final remote = await ref
          .read(apiServiceProvider)
          .listApprovals(config: cfg);
      _mergeApprovals(remote);
    } catch (_) {}
  }

  Future<void> _connectClientSocket() async {
    final cfg = state.config;
    if (cfg == null || !cfg.isConfigured || _clientWs != null) return;
    try {
      final base = Uri.parse(cfg.normalizedBaseUrl);
      final wsUri = base.replace(
        scheme: base.scheme == 'https' ? 'wss' : 'ws',
        path: '${base.path}/ws/client'.replaceAll('//', '/'),
        queryParameters: {'device_id': cfg.deviceId.trim()},
      );
      final socket = await WebSocket.connect(
        wsUri.toString(),
        headers: {
          'Authorization': 'Bearer ${cfg.apiAuthToken.trim()}',
          'x-device-id': cfg.deviceId.trim(),
        },
      ).timeout(const Duration(seconds: 8));
      _clientWs = socket;
      _clientWsSub = socket.listen(
        (raw) {
          try {
            final event = jsonDecode(raw.toString());
            if (event is Map<String, dynamic>) _handleBackendEvent(event);
          } catch (_) {}
        },
        onDone: _scheduleClientWsReconnect,
        onError: (_) => _scheduleClientWsReconnect(),
      );
      Timer.periodic(const Duration(seconds: 20), (timer) {
        if (_clientWs != socket) {
          timer.cancel();
        } else {
          try {
            socket.add(jsonEncode({'type': 'ping'}));
          } catch (_) {
            timer.cancel();
          }
        }
      });
    } catch (_) {
      _scheduleClientWsReconnect();
    }
  }

  void _scheduleClientWsReconnect() {
    _clientWs = null;
    _clientWsSub?.cancel();
    _clientWsSub = null;
    _clientWsReconnectTimer?.cancel();
    _clientWsReconnectTimer = Timer(
      const Duration(seconds: 3),
      _connectClientSocket,
    );
  }

  void _handleBackendEvent(Map<String, dynamic> event) {
    final type = event['type']?.toString();
    if (type == 'snapshot') {
      final approvals = (event['approvals'] as List<dynamic>? ?? [])
          .whereType<Map<String, dynamic>>()
          .map(ApprovalRequestRecord.fromJson)
          .toList();
      _mergeApprovals(approvals);
      final incoming = event['incoming_call'];
      if (incoming is Map<String, dynamic>) {
        final payload = IncomingCallPayload.tryFromMap(incoming);
        if (payload != null) _handleIncomingCall(payload);
      }
    } else if (type == 'approval_request') {
      final raw = event['approval'] is Map<String, dynamic>
          ? event['approval'] as Map<String, dynamic>
          : event;
      _mergeApprovals([ApprovalRequestRecord.fromJson(raw)]);
    } else if (type == 'approval_resolved') {
      final raw = event['approval'];
      if (raw is Map<String, dynamic>) {
        _mergeApprovals([ApprovalRequestRecord.fromJson(raw)]);
      }
    } else if (type == 'incoming_call') {
      final raw = event['call'] is Map<String, dynamic>
          ? event['call'] as Map<String, dynamic>
          : event;
      final payload = IncomingCallPayload.tryFromMap(raw);
      if (payload != null) _handleIncomingCall(payload);
    } else if (type == 'bridge_status') {
      refreshStatus();
    }
  }

  void _mergeApprovals(List<ApprovalRequestRecord> remote) {
    if (remote.isEmpty) return;
    final merged = Map<String, ApprovalRequestRecord>.fromEntries(
      state.approvals.map((a) => MapEntry(a.approvalId, a)),
    );
    for (final item in remote) {
      merged[item.approvalId] = item;
    }
    state = state.copyWith(approvals: merged.values.toList());
  }

  void _handleDataEvent(Map<String, dynamic> event) {
    final type = event['type']?.toString();
    if (type == 'transcript') {
      final speaker = (event['speaker'] ?? 'agent').toString();
      final text = (event['text'] ?? '').toString();
      final isFinal = event['is_final'] == true;
      if (text.trim().isEmpty) return;

      final list = List<TranscriptEntry>.from(state.transcripts);
      if (speaker == 'agent' &&
          !isFinal &&
          list.isNotEmpty &&
          !list.last.isFinal &&
          list.last.speaker == 'agent') {
        final updated = list.last.copyWith(text: '${list.last.text}$text');
        list[list.length - 1] = updated;
      } else {
        list.add(
          TranscriptEntry(
            id: _uuid.v4(),
            speaker: speaker,
            text: text,
            isFinal: isFinal,
            timestamp: DateTime.now(),
          ),
        );
      }
      state = state.copyWith(transcripts: list);
    } else if (type == 'task_progress') {
      final toolCallId = (event['tool_call_id'] ?? _uuid.v4()).toString();
      final title = (event['title'] ?? 'Tool execution').toString();
      final kind = (event['kind'] ?? 'tool').toString();
      final status = (event['status'] ?? 'in_progress').toString();

      final items = List<TaskProgressItem>.from(state.taskProgress);
      final idx = items.indexWhere((i) => i.toolCallId == toolCallId);
      if (idx >= 0) {
        items[idx] = items[idx].copyWith(title: title, status: status);
      } else {
        items.add(
          TaskProgressItem(
            toolCallId: toolCallId,
            title: title,
            kind: kind,
            status: status,
            updatedAt: DateTime.now(),
          ),
        );
      }
      state = state.copyWith(taskProgress: items);
    } else if (type == 'approval_request') {
      final record = ApprovalRequestRecord.fromJson(event);
      final existing = List<ApprovalRequestRecord>.from(state.approvals);
      final idx = existing.indexWhere((a) => a.approvalId == record.approvalId);
      if (idx == -1) {
        existing.add(record);
        state = state.copyWith(approvals: existing);
      }
    } else if (type == 'approval_resolved') {
      final approvalId = event['approval_id']?.toString();
      final status = ApprovalStatus.fromString(event['status']?.toString());
      if (approvalId != null) {
        final updated = state.approvals
            .map(
              (a) =>
                  a.approvalId == approvalId ? a.copyWith(status: status) : a,
            )
            .toList();
        state = state.copyWith(approvals: updated);
      }
    }
  }

  Future<void> decideApproval({
    required String approvalId,
    required String decision,
    String? optionId,
  }) async {
    final cfg = state.config;
    if (cfg == null) return;
    if (state.approvalInFlightIds.contains(approvalId)) return;

    final nextInFlight = Set<String>.from(state.approvalInFlightIds)
      ..add(approvalId);
    state = state.copyWith(approvalInFlightIds: nextInFlight);

    final api = ref.read(apiServiceProvider);
    try {
      final updated = await api.decideApproval(
        config: cfg,
        approvalId: approvalId,
        decision: decision,
        optionId: optionId,
      );
      final list = state.approvals
          .map((a) => a.approvalId == approvalId ? updated : a)
          .toList();
      state = state.copyWith(approvals: list);
    } catch (e) {
      state = state.copyWith(errorBanner: e.toString());
    } finally {
      final done = Set<String>.from(state.approvalInFlightIds)
        ..remove(approvalId);
      state = state.copyWith(approvalInFlightIds: done);
    }
  }

  Future<void> cancelActiveTask() async {
    final cfg = state.config;
    final callId = state.activeSession?.callId;
    if (cfg == null || callId == null) return;

    final api = ref.read(apiServiceProvider);
    final voice = ref.read(liveKitServiceProvider);
    try {
      await voice.sendDataCommand({'type': 'cancel_task', 'call_id': callId});
      await api.cancelTask(config: cfg, callId: callId);
      state = state.copyWith(statusBanner: 'Cancellation requested.');
    } catch (e) {
      state = state.copyWith(errorBanner: e.toString());
    }
  }

  Future<void> toggleMute() async {
    await ref.read(liveKitServiceProvider).toggleMute();
  }

  Future<void> toggleSpeaker() async {
    await ref.read(liveKitServiceProvider).toggleSpeaker();
  }

  Future<void> endActiveCall({String reason = 'ended_by_client'}) async {
    if (_actionInFlight) return;
    _actionInFlight = true;

    final cfg = state.config;
    final session = state.activeSession;
    final duration = state.callDurationSeconds;
    final api = ref.read(apiServiceProvider);
    final voice = ref.read(liveKitServiceProvider);
    final historyStore = ref.read(callHistoryStoreProvider);

    _stopCallTimers();

    try {
      await voice.disconnect();
      if (cfg != null && session != null) {
        try {
          await api.endCall(
            config: cfg,
            callId: session.callId,
            reason: reason,
          );
        } catch (_) {}
        await historyStore.upsert(
          CallHistoryEntry(
            callId: session.callId,
            bridgeId: session.bridgeId,
            workspace: session.workspace,
            status: CallStatus.ended,
            timestamp: session.createdAt,
            durationSeconds: duration,
          ),
        );
      }
      final history = await historyStore.load();
      state = state.copyWith(
        routePhase: AppRoutePhase.home,
        clearActiveJoin: true,
        clearActiveSession: true,
        callDurationSeconds: 0,
        history: history,
      );
    } finally {
      _actionInFlight = false;
    }
  }

  Future<void> clearHistory() async {
    await ref.read(callHistoryStoreProvider).clear();
    state = state.copyWith(history: const []);
  }

  Future<void> _handleFcmTokenRefresh(String newToken) async {
    state = state.copyWith(fcmToken: newToken);
    final cfg = state.config;
    if (cfg != null && cfg.isConfigured) {
      try {
        await ref
            .read(apiServiceProvider)
            .registerDevice(config: cfg, fcmToken: newToken);
      } catch (_) {}
    }
  }

  Future<void> _handleIncomingCall(IncomingCallPayload payload) async {
    if (payload.isExpired) return;
    if (_handledIncomingCallIds.contains(payload.callId)) return;
    if (state.routePhase == AppRoutePhase.activeCall) return;

    _handledIncomingCallIds.add(payload.callId);
    _incomingExpiryTimer?.cancel();
    final remaining = payload.expiresAt.toUtc().difference(
      DateTime.now().toUtc(),
    );
    if (remaining > Duration.zero) {
      _incomingExpiryTimer = Timer(remaining, () {
        if (state.routePhase == AppRoutePhase.incomingCall &&
            state.incomingCall?.callId == payload.callId) {
          state = state.copyWith(
            routePhase: AppRoutePhase.home,
            clearIncomingCall: true,
            errorBanner: 'Incoming call from ${payload.callerName} expired.',
          );
        }
      });
    }

    state = state.copyWith(
      routePhase: AppRoutePhase.incomingCall,
      incomingCall: payload,
      clearErrorBanner: true,
    );
  }

  Future<void> _handleNotificationAction(NotificationActionEvent event) async {
    await _handleIncomingCall(event.payload);
    if (event.action == NotificationCallAction.accept) {
      await acceptIncomingCall();
    } else if (event.action == NotificationCallAction.decline) {
      await declineIncomingCall();
    }
  }

  Future<void> acceptIncomingCall() async {
    if (_actionInFlight) return;
    final incoming = state.incomingCall;
    final cfg = state.config;
    if (incoming == null || cfg == null || !cfg.isConfigured) return;

    _actionInFlight = true;
    _incomingExpiryTimer?.cancel();
    state = state.copyWith(
      isBusy: true,
      clearErrorBanner: true,
      transcripts: const [],
      taskProgress: const [],
      approvals: const [],
      callDurationSeconds: 0,
    );

    final api = ref.read(apiServiceProvider);
    final voice = ref.read(liveKitServiceProvider);
    final notifications = ref.read(notificationServiceProvider);
    final historyStore = ref.read(callHistoryStoreProvider);

    try {
      await notifications.cancelIncomingCall(incoming.callId);
      final join = await api.answerCall(config: cfg, callId: incoming.callId);
      final session = await api.getCall(config: cfg, callId: incoming.callId);

      state = state.copyWith(
        routePhase: AppRoutePhase.activeCall,
        clearIncomingCall: true,
        activeJoin: join,
        activeSession: session,
        isBusy: false,
      );

      await voice.connect(join);
      final granted = await _safeCheckMicPermission();
      state = state.copyWith(micGranted: granted || true);
      _startCallTimers(cfg, join.callId);

      await historyStore.upsert(
        CallHistoryEntry(
          callId: session.callId,
          bridgeId: session.bridgeId,
          workspace: session.workspace,
          status: CallStatus.active,
          timestamp: session.createdAt,
        ),
      );
      state = state.copyWith(history: await historyStore.load());
    } catch (e) {
      await voice.disconnect();
      _stopCallTimers();
      state = state.copyWith(
        routePhase: AppRoutePhase.home,
        isBusy: false,
        clearIncomingCall: true,
        clearActiveJoin: true,
        clearActiveSession: true,
        errorBanner: e.toString(),
      );
    } finally {
      _actionInFlight = false;
    }
  }

  Future<void> declineIncomingCall() async {
    if (_actionInFlight) return;
    final incoming = state.incomingCall;
    final cfg = state.config;
    if (incoming == null) return;

    _actionInFlight = true;
    _incomingExpiryTimer?.cancel();
    final notifications = ref.read(notificationServiceProvider);
    final historyStore = ref.read(callHistoryStoreProvider);

    try {
      await notifications.cancelIncomingCall(incoming.callId);
      if (cfg != null && cfg.isConfigured) {
        try {
          await ref
              .read(apiServiceProvider)
              .declineCall(config: cfg, callId: incoming.callId);
        } catch (_) {}
      }
      await historyStore.upsert(
        CallHistoryEntry(
          callId: incoming.callId,
          bridgeId: incoming.bridgeId,
          workspace: incoming.workspace,
          status: CallStatus.rejected,
          timestamp: incoming.createdAt,
        ),
      );
      state = state.copyWith(
        routePhase: AppRoutePhase.home,
        clearIncomingCall: true,
        history: await historyStore.load(),
      );
    } finally {
      _actionInFlight = false;
    }
  }

  void clearBanners() {
    state = state.copyWith(clearErrorBanner: true, clearStatusBanner: true);
  }
}
