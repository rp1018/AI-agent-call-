import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rp_call/app/theme.dart';
import 'package:rp_call/core/network/api_models.dart';
import 'package:rp_call/core/storage/secure_storage_service.dart';
import 'package:rp_call/features/call_state/call_controller.dart';
import 'package:rp_call/features/incoming_calls/incoming_call_screen.dart';
import 'package:rp_call/services/api_service.dart';
import 'package:rp_call/services/firebase_service.dart';
import 'package:rp_call/services/livekit_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _MemStore implements KeyValueSecureStore {
  final Map<String, String> _d = {
    'rp_call_backend_url': 'http://127.0.0.1:8000',
    'rp_call_api_auth_token': 'tok',
    'rp_call_user_id': 'u1',
    'rp_call_device_id': 'android-1',
    'rp_call_device_name': 'Pixel',
  };

  @override
  Future<String?> read(String key) async => _d[key];

  @override
  Future<void> write(String key, String value) async => _d[key] = value;

  @override
  Future<void> delete(String key) async => _d.remove(key);
}

class _FakePush implements PushMessagingService {
  final _calls = StreamController<IncomingCallPayload>.broadcast();
  final _tokens = StreamController<String>.broadcast();

  @override
  bool get isInitialized => true;

  @override
  String? get initError => null;

  @override
  String? get currentToken => 'fcm-test-token';

  @override
  Stream<IncomingCallPayload> get incomingCalls => _calls.stream;

  @override
  Stream<String> get tokenRefreshes => _tokens.stream;

  void emitCall(IncomingCallPayload p) => _calls.add(p);

  @override
  Future<void> initialize() async {}

  @override
  Future<String?> refreshFcmToken() async => 'fcm-test-token';

  @override
  void dispose() {
    _calls.close();
    _tokens.close();
  }
}

class _FakeVoice implements VoiceTransportService {
  final _s = StreamController<LiveKitVoiceState>.broadcast();
  final _d = StreamController<Map<String, dynamic>>.broadcast();
  bool connected = false;

  @override
  LiveKitVoiceState get state => const LiveKitVoiceState();

  @override
  Stream<LiveKitVoiceState> get stateStream => _s.stream;

  @override
  Stream<Map<String, dynamic>> get dataEventStream => _d.stream;

  @override
  Future<void> connect(JoinCallResponse join) async {
    connected = true;
  }

  @override
  Future<void> sendDataCommand(Map<String, dynamic> payload) async {}

  @override
  Future<void> toggleMute() async {}

  @override
  Future<void> toggleSpeaker() async {}

  @override
  Future<void> disconnect() async {
    connected = false;
  }

  @override
  void dispose() {
    _s.close();
    _d.close();
  }
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test('IncomingCallPayload parses FCM map and detects expiry', () {
    final now = DateTime.now().toUtc();
    final valid = IncomingCallPayload.tryFromMap({
      'call_id': 'c1',
      'room_name': 'rp-call-c1',
      'caller_name': 'Antigravity',
      'reason': 'Tests passed',
      'created_at': now.toIso8601String(),
      'expires_at': now.add(const Duration(seconds: 30)).toIso8601String(),
    });
    expect(valid, isNotNull);
    expect(valid!.isExpired, isFalse);

    final expired = IncomingCallPayload.tryFromMap({
      'call_id': 'c2',
      'room_name': 'rp-call-c2',
      'expires_at': now.subtract(const Duration(seconds: 5)).toIso8601String(),
    });
    expect(expired!.isExpired, isTrue);
  });

  test('CallController handles incoming FCM call accept and decline', () async {
    final push = _FakePush();
    final voice = _FakeVoice();
    bool declinedSent = false;

    final mockHttp = MockClient((req) async {
      if (req.url.path == '/health') {
        return http.Response(
          jsonEncode({'status': 'ok', 'bridge_online': true, 'antigravity_ready': true, 'active_calls': 0}),
          200,
        );
      }
      if (req.url.path == '/api/devices/register') {
        return http.Response(
          jsonEncode({
            'device_id': 'android-1',
            'user_id': 'u1',
            'platform': 'android',
            'device_name': 'Pixel',
            'app_version': '1.0.0',
            'registered_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      if (req.url.path == '/api/calls/call-in-1/answer') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-in-1',
            'room_name': 'rp-call-in-1',
            'livekit_url': 'wss://lk.example.com',
            'access_token': 'jwt-in-1',
            'participant_identity': 'android-1',
            'bridge_online': true,
          }),
          200,
        );
      }
      if (req.url.path == '/api/calls/call-in-1') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-in-1',
            'user_id': 'u1',
            'device_id': 'android-1',
            'bridge_id': 'win-pc',
            'room_name': 'rp-call-in-1',
            'status': 'active',
            'created_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      if (req.url.path == '/api/calls/call-in-2/decline') {
        declinedSent = true;
        return http.Response(
          jsonEncode({
            'call_id': 'call-in-2',
            'user_id': 'u1',
            'device_id': 'android-1',
            'bridge_id': 'win-pc',
            'room_name': 'rp-call-in-2',
            'status': 'rejected',
            'created_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      return http.Response('[]', 200);
    });

    final container = ProviderContainer(
      overrides: [
        secureStorageProvider.overrideWithValue(SecureStorageService(store: _MemStore())),
        apiServiceProvider.overrideWithValue(ApiService(client: mockHttp)),
        liveKitServiceProvider.overrideWithValue(voice),
        firebaseServiceProvider.overrideWithValue(push),
      ],
    );
    addTearDown(container.dispose);

    final ctrl = container.read(appControllerProvider.notifier);
    await ctrl.bootstrap(checkMic: false, initPush: false);

    // 1. Incoming call 1 -> Accept -> ActiveCall
    final now = DateTime.now().toUtc();
    push.emitCall(IncomingCallPayload(
      callId: 'call-in-1',
      roomName: 'rp-call-in-1',
      bridgeId: 'win-pc',
      callerName: 'Antigravity',
      reason: 'Build complete',
      createdAt: now,
      expiresAt: now.add(const Duration(seconds: 40)),
    ));
    await Future<void>.delayed(Duration.zero);
    expect(container.read(appControllerProvider).routePhase, AppRoutePhase.incomingCall);

    await ctrl.acceptIncomingCall();
    expect(container.read(appControllerProvider).routePhase, AppRoutePhase.activeCall);
    expect(voice.connected, isTrue);

    await ctrl.endActiveCall();
    expect(container.read(appControllerProvider).routePhase, AppRoutePhase.home);

    // 2. Incoming call 2 -> Decline -> Home + backend notified
    push.emitCall(IncomingCallPayload(
      callId: 'call-in-2',
      roomName: 'rp-call-in-2',
      bridgeId: 'win-pc',
      callerName: 'Antigravity',
      reason: 'Need approval',
      createdAt: now,
      expiresAt: now.add(const Duration(seconds: 40)),
    ));
    await Future<void>.delayed(Duration.zero);
    await ctrl.declineIncomingCall();
    expect(declinedSent, isTrue);
    expect(container.read(appControllerProvider).routePhase, AppRoutePhase.home);

    push.dispose();
    voice.dispose();
  });

  testWidgets('IncomingCallScreen renders caller, reason, Accept and Decline',
      (tester) async {
    final now = DateTime.now().toUtc();
    final call = IncomingCallPayload(
      callId: 'c-ui',
      roomName: 'rp-call-ui',
      bridgeId: 'win-pc',
      callerName: 'Antigravity',
      reason: 'Code review ready',
      createdAt: now,
      expiresAt: now.add(const Duration(seconds: 30)),
    );

    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(
          theme: AppTheme.darkTheme,
          home: IncomingCallScreen(call: call),
        ),
      ),
    );
    await tester.pump();

    expect(find.text('Antigravity'), findsOneWidget);
    expect(find.text('Code review ready'), findsOneWidget);
    expect(find.text('Accept'), findsOneWidget);
    expect(find.text('Decline'), findsOneWidget);
  });
}
