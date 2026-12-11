import 'dart:async';
import 'dart:convert';

import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import '../core/network/api_models.dart';

enum NotificationCallAction { open, accept, decline }

class NotificationActionEvent {
  final IncomingCallPayload payload;
  final NotificationCallAction action;

  const NotificationActionEvent({
    required this.payload,
    required this.action,
  });
}

@pragma('vm:entry-point')
void notificationTapBackground(NotificationResponse response) {
  // Handled via getNotificationAppLaunchDetails when launched from background/terminated state.
}

class NotificationService {
  static const incomingChannelId = 'rp_call_incoming_calls';
  static const incomingChannelName = 'Incoming Antigravity Calls';
  static const incomingChannelDesc =
      'High-priority notifications for Antigravity outbound voice calls';

  static const actionAcceptId = 'RP_CALL_ACCEPT';
  static const actionDeclineId = 'RP_CALL_DECLINE';

  final FlutterLocalNotificationsPlugin _plugin =
      FlutterLocalNotificationsPlugin();
  final _actionController =
      StreamController<NotificationActionEvent>.broadcast();

  bool _initialized = false;
  final Set<String> _shownCallIds = <String>{};

  Stream<NotificationActionEvent> get actionStream => _actionController.stream;

  Future<NotificationActionEvent?> initialize() async {
    if (_initialized) return null;

    const androidInit = AndroidInitializationSettings('@mipmap/ic_launcher');
    const initSettings = InitializationSettings(android: androidInit);

    await _plugin.initialize(
      settings: initSettings,
      onDidReceiveNotificationResponse: _onNotificationResponse,
      onDidReceiveBackgroundNotificationResponse: notificationTapBackground,
    );

    final androidPlugin = _plugin.resolvePlatformSpecificImplementation<
        AndroidFlutterLocalNotificationsPlugin>();
    if (androidPlugin != null) {
      await androidPlugin.createNotificationChannel(
        const AndroidNotificationChannel(
          incomingChannelId,
          incomingChannelName,
          description: incomingChannelDesc,
          importance: Importance.max,
          playSound: true,
          enableVibration: true,
        ),
      );
    }

    _initialized = true;

    final launchDetails = await _plugin.getNotificationAppLaunchDetails();
    if (launchDetails != null &&
        launchDetails.didNotificationLaunchApp &&
        launchDetails.notificationResponse != null) {
      return _parseResponse(launchDetails.notificationResponse!);
    }
    return null;
  }

  Future<bool> requestPermissions() async {
    final androidPlugin = _plugin.resolvePlatformSpecificImplementation<
        AndroidFlutterLocalNotificationsPlugin>();
    if (androidPlugin == null) return false;
    final granted =
        await androidPlugin.requestNotificationsPermission() ?? true;
    await androidPlugin.requestFullScreenIntentPermission();
    return granted;
  }

  Future<void> showIncomingCall(IncomingCallPayload call) async {
    if (!_initialized) {
      await initialize();
    }
    if (call.isExpired) return;
    if (_shownCallIds.contains(call.callId)) return;
    _shownCallIds.add(call.callId);

    final notificationId = _notificationIdForCall(call.callId);
    final payloadJson = jsonEncode(call.toJson());
    final body = (call.reason != null && call.reason!.isNotEmpty)
        ? '${call.callerName} • ${call.reason}'
        : '${call.callerName} is calling…';

    final remainingMs = call.expiresAt
        .toUtc()
        .difference(DateTime.now().toUtc())
        .inMilliseconds;
    final timeoutMs = remainingMs > 1000 ? remainingMs : 45000;

    final androidDetails = AndroidNotificationDetails(
      incomingChannelId,
      incomingChannelName,
      channelDescription: incomingChannelDesc,
      importance: Importance.max,
      priority: Priority.max,
      category: AndroidNotificationCategory.call,
      fullScreenIntent: true,
      ongoing: true,
      autoCancel: false,
      timeoutAfter: timeoutMs,
      actions: const [
        AndroidNotificationAction(
          actionAcceptId,
          'Accept',
          showsUserInterface: true,
        ),
        AndroidNotificationAction(
          actionDeclineId,
          'Decline',
          showsUserInterface: true,
          cancelNotification: true,
        ),
      ],
    );

    await _plugin.show(
      id: notificationId,
      title: 'Incoming Antigravity Call',
      body: body,
      notificationDetails: NotificationDetails(android: androidDetails),
      payload: payloadJson,
    );
  }

  Future<void> cancelIncomingCall(String callId) async {
    _shownCallIds.remove(callId);
    try {
      await _plugin.cancel(id: _notificationIdForCall(callId));
    } catch (_) {}
  }

  void _onNotificationResponse(NotificationResponse response) {
    final parsed = _parseResponse(response);
    if (parsed != null && !_actionController.isClosed) {
      _actionController.add(parsed);
    }
  }

  NotificationActionEvent? _parseResponse(NotificationResponse response) {
    final raw = response.payload;
    if (raw == null || raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw) as Map<String, dynamic>;
      final call = IncomingCallPayload.tryFromMap(decoded);
      if (call == null) return null;
      final action = switch (response.actionId) {
        actionAcceptId => NotificationCallAction.accept,
        actionDeclineId => NotificationCallAction.decline,
        _ => NotificationCallAction.open,
      };
      return NotificationActionEvent(payload: call, action: action);
    } catch (_) {
      return null;
    }
  }

  int _notificationIdForCall(String callId) => callId.hashCode & 0x7fffffff;

  void dispose() {
    _actionController.close();
  }
}
