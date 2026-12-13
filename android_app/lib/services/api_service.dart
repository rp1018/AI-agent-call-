import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../core/config/app_config.dart';
import '../core/errors/app_exception.dart';
import '../core/network/api_models.dart';

class ApiService {
  final http.Client _client;
  static const _timeout = Duration(seconds: 12);

  ApiService({http.Client? client}) : _client = client ?? http.Client();

  Map<String, String> _headers(AppConfig config, {bool includeDevice = true}) {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
      'Authorization': 'Bearer ${config.apiAuthToken.trim()}',
    };
    if (config.userId.trim().isNotEmpty) {
      headers['X-User-Id'] = config.userId.trim();
    }
    if (includeDevice && config.deviceId.trim().isNotEmpty) {
      headers['X-Device-Id'] = config.deviceId.trim();
    }
    return headers;
  }

  Future<HealthResponse> checkHealth(AppConfig config) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/health');
    try {
      final res = await _client.get(uri).timeout(_timeout);
      final body = _decodeMap(res.body);
      if (res.statusCode >= 200 && res.statusCode < 300) {
        return HealthResponse.fromJson(body);
      }
      throw _toException(res.statusCode, body);
    } on AppException {
      rethrow;
    } on SocketException {
      throw const AppException(
        code: 'network_error',
        message: 'Unable to reach RP CALL backend server.',
      );
    } on TimeoutException {
      throw const AppException(
        code: 'timeout',
        message: 'Backend health check timed out.',
      );
    } catch (e) {
      throw AppException(
        code: 'request_failed',
        message: 'Health check failed: $e',
      );
    }
  }

  Future<DeviceRecord> registerDevice({
    required AppConfig config,
    String? fcmToken,
    String appVersion = '1.0.0',
  }) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/devices/register');
    final payload = {
      'device_id': config.deviceId.trim(),
      'platform': 'android',
      'device_name': config.deviceName.trim(),
      'app_version': appVersion,
      if (fcmToken != null && fcmToken.trim().isNotEmpty)
        'fcm_token': fcmToken.trim(),
    };

    try {
      final res = await _client
          .post(
            uri,
            headers: _headers(config, includeDevice: false),
            body: jsonEncode(payload),
          )
          .timeout(_timeout);
      final body = _decodeMap(res.body);
      if (res.statusCode >= 200 && res.statusCode < 300) {
        return DeviceRecord.fromJson(body);
      }
      throw _toException(res.statusCode, body);
    } on AppException {
      rethrow;
    } on SocketException {
      throw const AppException(
        code: 'network_error',
        message: 'Network unavailable while registering device.',
      );
    } catch (e) {
      throw AppException(
        code: 'register_failed',
        message: 'Device registration failed: $e',
      );
    }
  }

  Future<List<BridgeStatusRecord>> getBridgeStatus(AppConfig config) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/bridge/status');
    final res = await _send(
      () => _client.get(uri, headers: _headers(config)).timeout(_timeout),
    );
    final decoded = _decodeList(res.body);
    return decoded
        .whereType<Map<String, dynamic>>()
        .map(BridgeStatusRecord.fromJson)
        .toList();
  }

  Future<JoinCallResponse> startCall({
    required AppConfig config,
    String? workspace,
    String? bridgeId,
  }) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/calls/start');
    final payload = <String, dynamic>{
      'device_id': config.deviceId.trim(),
      if (workspace != null && workspace.trim().isNotEmpty)
        'workspace': workspace.trim(),
      if (bridgeId != null && bridgeId.trim().isNotEmpty)
        'bridge_id': bridgeId.trim(),
    };
    final res = await _send(
      () => _client
          .post(uri, headers: _headers(config), body: jsonEncode(payload))
          .timeout(_timeout),
    );
    return JoinCallResponse.fromJson(_decodeMap(res.body));
  }

  Future<JoinCallResponse> answerCall({
    required AppConfig config,
    required String callId,
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/calls/$callId/answer',
    );
    final res = await _send(
      () => _client
          .post(
            uri,
            headers: _headers(config),
            body: jsonEncode({'device_id': config.deviceId.trim()}),
          )
          .timeout(_timeout),
    );
    return JoinCallResponse.fromJson(_decodeMap(res.body));
  }

  Future<CallSession> declineCall({
    required AppConfig config,
    required String callId,
    String reason = 'declined_by_user',
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/calls/$callId/decline',
    );
    final res = await _send(
      () => _client
          .post(
            uri,
            headers: _headers(config),
            body: jsonEncode({
              'device_id': config.deviceId.trim(),
              'reason': reason,
            }),
          )
          .timeout(_timeout),
    );
    return CallSession.fromJson(_decodeMap(res.body));
  }

  Future<CallSession> getCall({
    required AppConfig config,
    required String callId,
  }) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/calls/$callId');
    final res = await _send(
      () => _client.get(uri, headers: _headers(config)).timeout(_timeout),
    );
    return CallSession.fromJson(_decodeMap(res.body));
  }

  Future<JoinCallResponse> joinCall({
    required AppConfig config,
    required String callId,
  }) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/calls/$callId/join')
        .replace(queryParameters: {'device_id': config.deviceId.trim()});
    final res = await _send(
      () => _client.get(uri, headers: _headers(config)).timeout(_timeout),
    );
    return JoinCallResponse.fromJson(_decodeMap(res.body));
  }

  Future<void> sendPrompt({
    required AppConfig config,
    required String callId,
    required String text,
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/calls/$callId/prompt',
    );
    await _send(
      () => _client
          .post(
            uri,
            headers: _headers(config),
            body: jsonEncode({'text': text}),
          )
          .timeout(_timeout),
    );
  }

  Future<void> cancelTask({
    required AppConfig config,
    required String callId,
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/calls/$callId/cancel',
    );
    await _send(
      () => _client.post(uri, headers: _headers(config)).timeout(_timeout),
    );
  }

  Future<CallSession> endCall({
    required AppConfig config,
    required String callId,
    String reason = 'ended_by_client',
  }) async {
    final uri = Uri.parse('${config.normalizedBaseUrl}/api/calls/$callId/end');
    final res = await _send(
      () => _client
          .post(
            uri,
            headers: _headers(config),
            body: jsonEncode({
              'device_id': config.deviceId.trim(),
              'reason': reason,
            }),
          )
          .timeout(_timeout),
    );
    return CallSession.fromJson(_decodeMap(res.body));
  }

  Future<List<Map<String, dynamic>>> getCallEvents({
    required AppConfig config,
    required String callId,
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/calls/$callId/events',
    );
    final res = await _send(
      () => _client.get(uri, headers: _headers(config)).timeout(_timeout),
    );
    return _decodeList(res.body).whereType<Map<String, dynamic>>().toList();
  }

  Future<List<ApprovalRequestRecord>> listApprovals({
    required AppConfig config,
    String? callId,
  }) async {
    final uri = callId == null
        ? Uri.parse('${config.normalizedBaseUrl}/api/approvals')
        : Uri.parse('${config.normalizedBaseUrl}/api/calls/$callId/approvals');
    final res = await _send(
      () => _client.get(uri, headers: _headers(config)).timeout(_timeout),
    );
    return _decodeList(res.body)
        .whereType<Map<String, dynamic>>()
        .map(ApprovalRequestRecord.fromJson)
        .toList();
  }

  Future<ApprovalRequestRecord> decideApproval({
    required AppConfig config,
    required String approvalId,
    required String decision, // 'approve' | 'reject'
    String? optionId,
  }) async {
    final uri = Uri.parse(
      '${config.normalizedBaseUrl}/api/approvals/$approvalId/decide',
    );
    final payload = <String, dynamic>{
      'decision': decision,
      if (optionId != null && optionId.isNotEmpty) 'option_id': optionId,
    };
    final res = await _send(
      () => _client
          .post(uri, headers: _headers(config), body: jsonEncode(payload))
          .timeout(_timeout),
    );
    return ApprovalRequestRecord.fromJson(_decodeMap(res.body));
  }

  Future<http.Response> _send(Future<http.Response> Function() fn) async {
    try {
      final res = await fn();
      if (res.statusCode >= 200 && res.statusCode < 300) {
        return res;
      }
      throw _toException(res.statusCode, _decodeMap(res.body));
    } on AppException {
      rethrow;
    } on SocketException {
      throw const AppException(
        code: 'network_error',
        message: 'Network unavailable.',
      );
    } on TimeoutException {
      throw const AppException(code: 'timeout', message: 'Request timed out.');
    }
  }

  Map<String, dynamic> _decodeMap(String raw) {
    if (raw.trim().isEmpty) return {};
    try {
      final decoded = jsonDecode(raw);
      return decoded is Map<String, dynamic> ? decoded : {'raw': decoded};
    } catch (_) {
      return {'detail': raw};
    }
  }

  List<dynamic> _decodeList(String raw) {
    if (raw.trim().isEmpty) return [];
    final decoded = jsonDecode(raw);
    return decoded is List<dynamic> ? decoded : const [];
  }

  AppException _toException(int statusCode, Map<String, dynamic> body) {
    final detail =
        (body['detail'] ?? body['message'] ?? 'Request failed ($statusCode)')
            .toString();
    if (statusCode == 401) {
      return AppException(
        code: 'unauthorized',
        message: 'Authentication failed or token expired. Update your token in Settings.',
        statusCode: 401,
      );
    }
    if (statusCode == 503) {
      return AppException(
        code: 'bridge_offline',
        message: detail,
        statusCode: 503,
      );
    }
    return AppException(
      code: 'http_$statusCode',
      message: detail,
      statusCode: statusCode,
    );
  }
}
