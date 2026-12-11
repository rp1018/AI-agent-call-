import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:rp_call/core/config/app_config.dart';
import 'package:rp_call/core/errors/app_exception.dart';
import 'package:rp_call/core/network/api_models.dart';
import 'package:rp_call/services/api_service.dart';

void main() {
  const config = AppConfig(
    backendUrl: 'http://127.0.0.1:8000',
    apiAuthToken: 'secret-token',
    userId: 'rp-owner',
    deviceId: 'pixel-8',
    deviceName: 'Pixel 8',
  );

  test('ApiService checks health and registers device with auth headers', () async {
    final mockClient = MockClient((request) async {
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
      if (request.url.path == '/api/devices/register') {
        expect(request.headers['Authorization'], 'Bearer secret-token');
        expect(request.headers['X-User-Id'], 'rp-owner');
        return http.Response(
          jsonEncode({
            'device_id': 'pixel-8',
            'user_id': 'rp-owner',
            'platform': 'android',
            'device_name': 'Pixel 8',
            'app_version': '1.0.0',
            'registered_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      return http.Response('Not found', 404);
    });

    final api = ApiService(client: mockClient);
    final health = await api.checkHealth(config);
    expect(health.status, 'ok');
    expect(health.bridgeOnline, isTrue);
    expect(health.antigravityReady, isTrue);

    final dev = await api.registerDevice(config: config);
    expect(dev.deviceId, 'pixel-8');
  });

  test('ApiService handles 401 unauthorized and 503 bridge offline', () async {
    final api401 = ApiService(
      client: MockClient((_) async => http.Response('{"detail":"Invalid"}', 401)),
    );
    await expectLater(
      () => api401.startCall(config: config),
      throwsA(isA<AppException>().having((e) => e.isUnauthorized, 'unauth', true)),
    );

    final api503 = ApiService(
      client: MockClient(
        (_) async => http.Response('{"detail":"PC bridge offline"}', 503),
      ),
    );
    await expectLater(
      () => api503.startCall(config: config),
      throwsA(isA<AppException>().having((e) => e.isBridgeOffline, 'offline', true)),
    );
  });

  test('ApiService supports call lifecycle and approval decision', () async {
    final mockClient = MockClient((request) async {
      if (request.url.path == '/api/calls/start') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-123',
            'room_name': 'rp-call-call-123',
            'livekit_url': 'wss://lk.example.com',
            'access_token': 'jwt-token',
            'participant_identity': 'android-pixel-8',
            'bridge_online': true,
          }),
          200,
        );
      }
      if (request.url.path == '/api/approvals/appr-1/decide') {
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        expect(body['decision'], 'approve');
        return http.Response(
          jsonEncode({
            'approval_id': 'appr-1',
            'call_id': 'call-123',
            'bridge_id': 'win-pc-primary',
            'tool_name': 'write_file',
            'title': 'Write file.txt',
            'kind': 'edit',
            'status': 'approved',
            'selected_option_id': 'allow',
            'created_at': '2026-12-10T12:00:00Z',
            'expires_at': '2026-12-10T12:01:30Z',
          }),
          200,
        );
      }
      if (request.url.path == '/api/calls/call-123/end') {
        return http.Response(
          jsonEncode({
            'call_id': 'call-123',
            'user_id': 'rp-owner',
            'device_id': 'pixel-8',
            'bridge_id': 'win-pc-primary',
            'room_name': 'rp-call-call-123',
            'status': 'ended',
            'created_at': '2026-12-10T12:00:00Z',
          }),
          200,
        );
      }
      return http.Response('{}', 200);
    });

    final api = ApiService(client: mockClient);
    final join = await api.startCall(config: config);
    expect(join.callId, 'call-123');
    expect(join.accessToken, 'jwt-token');

    final appr = await api.decideApproval(
      config: config,
      approvalId: 'appr-1',
      decision: 'approve',
    );
    expect(appr.status, ApprovalStatus.approved);

    final ended = await api.endCall(config: config, callId: 'call-123');
    expect(ended.status, CallStatus.ended);
  });
}
