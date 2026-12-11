import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';

import '../core/network/api_models.dart';
import 'notification_service.dart';

@pragma('vm:entry-point')
Future<void> firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  try {
    await Firebase.initializeApp();
  } catch (_) {}

  final call = IncomingCallPayload.tryFromMap(message.data);
  if (call == null || call.isExpired) return;

  final notifications = NotificationService();
  await notifications.initialize();
  await notifications.showIncomingCall(call);
}

abstract class PushMessagingService {
  bool get isInitialized;
  String? get initError;
  String? get currentToken;
  Stream<IncomingCallPayload> get incomingCalls;
  Stream<String> get tokenRefreshes;

  Future<void> initialize();
  Future<String?> refreshFcmToken();
  void dispose();
}

class FirebaseService implements PushMessagingService {
  bool _initialized = false;
  String? _initError;
  String? _currentToken;

  final _incomingCallController =
      StreamController<IncomingCallPayload>.broadcast();
  final _tokenRefreshController = StreamController<String>.broadcast();

  @override
  bool get isInitialized => _initialized;

  @override
  String? get initError => _initError;

  @override
  String? get currentToken => _currentToken;

  @override
  Stream<IncomingCallPayload> get incomingCalls =>
      _incomingCallController.stream;

  @override
  Stream<String> get tokenRefreshes => _tokenRefreshController.stream;

  @override
  Future<void> initialize() async {
    if (_initialized) return;
    try {
      await Firebase.initializeApp();
      _initialized = true;
      _initError = null;
    } catch (e) {
      _initialized = false;
      _initError = 'Firebase initialization failed: $e';
      return;
    }

    final messaging = FirebaseMessaging.instance;
    await messaging.requestPermission(
      alert: true,
      badge: true,
      sound: true,
    );

    _currentToken = await messaging.getToken();

    messaging.onTokenRefresh.listen((newToken) {
      _currentToken = newToken;
      if (!_tokenRefreshController.isClosed) {
        _tokenRefreshController.add(newToken);
      }
    });

    FirebaseMessaging.onMessage.listen((RemoteMessage message) {
      final call = IncomingCallPayload.tryFromMap(message.data);
      if (call != null && !call.isExpired) {
        _incomingCallController.add(call);
      }
    });

    FirebaseMessaging.onMessageOpenedApp.listen((RemoteMessage message) {
      final call = IncomingCallPayload.tryFromMap(message.data);
      if (call != null && !call.isExpired) {
        _incomingCallController.add(call);
      }
    });

    final initialMessage = await messaging.getInitialMessage();
    if (initialMessage != null) {
      final call = IncomingCallPayload.tryFromMap(initialMessage.data);
      if (call != null && !call.isExpired) {
        _incomingCallController.add(call);
      }
    }
  }

  @override
  Future<String?> refreshFcmToken() async {
    if (!_initialized) return null;
    _currentToken = await FirebaseMessaging.instance.getToken();
    return _currentToken;
  }

  @override
  void dispose() {
    _incomingCallController.close();
    _tokenRefreshController.close();
  }
}
