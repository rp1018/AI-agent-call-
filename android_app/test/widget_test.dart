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
import 'package:rp_call/features/active_call/active_call_screen.dart';
import 'package:rp_call/features/call_state/call_controller.dart';
import 'package:rp_call/features/home/home_screen.dart';
import 'package:rp_call/services/api_service.dart';
import 'package:rp_call/services/livekit_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _TestSecureStore implements KeyValueSecureStore {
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

class _TestVoiceService implements VoiceTransportService {
  LiveKitVoiceState _state = const LiveKitVoiceState();
  final _stateCtrl = StreamController<LiveKitVoiceState>.broadcast();
  final _dataCtrl = StreamController<Map<String, dynamic>>.broadcast();

  @override
  LiveKitVoiceState get state => _state;

  @override
  Stream<LiveKitVoiceState> get stateStream => _stateCtrl.stream;

  @override
  Stream<Map<String, dynamic>> get dataEventStream => _dataCtrl.stream;

  void emitData(Map<String, dynamic> event) => _dataCtrl.add(event);

  @override
  Future<void> connect(JoinCallResponse join) async {}

  @override
  Future<void> sendDataCommand(Map<String, dynamic> payload) async {}

  @override
  Future<void> toggleMute() async {}

  @override
  Future<void> toggleSpeaker() async {}

  @override
  Future<void> disconnect() async {}

  @override
  void dispose() {
    _stateCtrl.close();
    _dataCtrl.close();
  }
}

ApiService _mockApi() => ApiService(
  client: MockClient((request) async {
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
    return http.Response('[]', 200);
  }),
);

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets('HomeScreen renders RP CALL status and Call Antigravity button', (
    tester,
  ) async {
    final voice = _TestVoiceService();
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          secureStorageProvider.overrideWithValue(
            SecureStorageService(store: _TestSecureStore()),
          ),
          apiServiceProvider.overrideWithValue(_mockApi()),
          liveKitServiceProvider.overrideWithValue(voice),
        ],
        child: MaterialApp(theme: AppTheme.darkTheme, home: const HomeScreen()),
      ),
    );
    await tester.pump();

    expect(find.text('RP CALL'), findsOneWidget);
    expect(find.text('System Status'), findsOneWidget);
    expect(find.text('Call Antigravity'), findsOneWidget);
    expect(find.text('Approvals'), findsOneWidget);
    await tester.scrollUntilVisible(
      find.text('Recent Calls'),
      300,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Recent Calls'), findsOneWidget);

    voice.dispose();
  });

  testWidgets(
    'ActiveCallScreen renders transcripts, task progress, and ApprovalCard',
    (tester) async {
      final voice = _TestVoiceService();
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            secureStorageProvider.overrideWithValue(
              SecureStorageService(store: _TestSecureStore()),
            ),
            apiServiceProvider.overrideWithValue(_mockApi()),
            liveKitServiceProvider.overrideWithValue(voice),
          ],
          child: MaterialApp(
            theme: AppTheme.darkTheme,
            home: const ActiveCallScreen(),
          ),
        ),
      );

      final element = tester.element(find.byType(ActiveCallScreen));
      final container = ProviderScope.containerOf(element);
      await tester.runAsync(() async {
        await container
            .read(appControllerProvider.notifier)
            .bootstrap(checkMic: false);
      });

      voice.emitData({
        'type': 'transcript',
        'speaker': 'user',
        'text': 'Fix the test',
        'is_final': true,
      });
      voice.emitData({
        'type': 'task_progress',
        'tool_call_id': 't1',
        'title': 'Edit main.dart',
        'kind': 'edit',
        'status': 'in_progress',
      });
      voice.emitData({
        'type': 'approval_request',
        'approval_id': 'appr-1',
        'call_id': 'c1',
        'tool_name': 'write_file',
        'title': 'Modify main.dart',
        'kind': 'edit',
        'locations': ['lib/main.dart'],
      });
      await tester.pump();

      expect(find.text('Fix the test'), findsOneWidget);
      expect(find.text('Edit main.dart'), findsOneWidget);
      expect(find.text('Modify main.dart'), findsOneWidget);
      expect(find.text('Approve'), findsOneWidget);
      expect(find.text('Reject'), findsOneWidget);

      voice.dispose();
    },
  );
}
