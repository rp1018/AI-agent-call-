import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'app/theme.dart';
import 'features/active_call/active_call_screen.dart';
import 'features/call_state/call_controller.dart';
import 'features/home/home_screen.dart';
import 'features/incoming_calls/incoming_call_screen.dart';
import 'services/firebase_service.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  FirebaseMessaging.onBackgroundMessage(firebaseMessagingBackgroundHandler);
  runApp(const ProviderScope(child: RpCallApp()));
}

class RpCallApp extends ConsumerStatefulWidget {
  const RpCallApp({super.key});

  @override
  ConsumerState<RpCallApp> createState() => _RpCallAppState();
}

class _RpCallAppState extends ConsumerState<RpCallApp>
    with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    Future.microtask(() {
      ref.read(appControllerProvider.notifier).bootstrap();
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final ctrl = ref.read(appControllerProvider.notifier);
    final appState = ref.read(appControllerProvider);
    if (state == AppLifecycleState.resumed &&
        appState.routePhase == AppRoutePhase.home) {
      ctrl.refreshStatus();
    } else if (state == AppLifecycleState.detached &&
        appState.routePhase == AppRoutePhase.activeCall) {
      ctrl.endActiveCall(reason: 'app_detached');
    }
  }

  @override
  Widget build(BuildContext context) {
    final routePhase =
        ref.watch(appControllerProvider.select((s) => s.routePhase));
    final incomingCall =
        ref.watch(appControllerProvider.select((s) => s.incomingCall));

    return MaterialApp(
      title: 'RP CALL',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.darkTheme,
      home: switch (routePhase) {
        AppRoutePhase.loading => const Scaffold(
            backgroundColor: AppTheme.background,
            body: Center(
              child: CircularProgressIndicator(color: AppTheme.accent),
            ),
          ),
        AppRoutePhase.home => const HomeScreen(),
        AppRoutePhase.incomingCall => incomingCall != null
            ? IncomingCallScreen(call: incomingCall)
            : const HomeScreen(),
        AppRoutePhase.activeCall => const ActiveCallScreen(),
      },
    );
  }
}
