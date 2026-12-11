import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:permission_handler/permission_handler.dart';

import '../../app/theme.dart';
import '../../core/config/app_config.dart';
import '../call_state/call_controller.dart';

class SettingsScreen extends ConsumerStatefulWidget {
  const SettingsScreen({super.key});

  @override
  ConsumerState<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends ConsumerState<SettingsScreen> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _urlCtrl;
  late final TextEditingController _tokenCtrl;
  late final TextEditingController _userCtrl;
  late final TextEditingController _deviceIdCtrl;
  late final TextEditingController _deviceNameCtrl;
  bool _obscureToken = true;

  @override
  void initState() {
    super.initState();
    final cfg = ref.read(appControllerProvider).config;
    _urlCtrl = TextEditingController(text: cfg?.backendUrl ?? '');
    _tokenCtrl = TextEditingController(text: cfg?.apiAuthToken ?? '');
    _userCtrl = TextEditingController(text: cfg?.userId ?? 'rp-owner');
    _deviceIdCtrl = TextEditingController(text: cfg?.deviceId ?? '');
    _deviceNameCtrl = TextEditingController(text: cfg?.deviceName ?? '');
  }

  @override
  void dispose() {
    _urlCtrl.dispose();
    _tokenCtrl.dispose();
    _userCtrl.dispose();
    _deviceIdCtrl.dispose();
    _deviceNameCtrl.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    final next = AppConfig(
      backendUrl: _urlCtrl.text.trim(),
      apiAuthToken: _tokenCtrl.text.trim(),
      userId: _userCtrl.text.trim(),
      deviceId: _deviceIdCtrl.text.trim(),
      deviceName: _deviceNameCtrl.text.trim(),
    );
    await ref.read(appControllerProvider.notifier).saveSettings(next);
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(appControllerProvider);
    final controller = ref.read(appControllerProvider.notifier);

    return SafeArea(
      child: Form(
        key: _formKey,
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            const Text(
              'Settings',
              style: TextStyle(
                color: AppTheme.textPrimary,
                fontSize: 22,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 4),
            const Text(
              'Backend connection, secure credentials, and microphone permissions.',
              style: TextStyle(color: AppTheme.textSecondary, fontSize: 13),
            ),
            const SizedBox(height: 20),
            TextFormField(
              controller: _urlCtrl,
              keyboardType: TextInputType.url,
              decoration: const InputDecoration(
                labelText: 'Backend URL',
                hintText: 'http://192.168.1.10:8000',
              ),
              validator: (v) {
                final val = (v ?? '').trim();
                if (val.isEmpty) return 'Backend URL is required';
                if (!val.startsWith('http://') && !val.startsWith('https://')) {
                  return 'Must start with http:// or https://';
                }
                return null;
              },
            ),
            const SizedBox(height: 14),
            TextFormField(
              controller: _tokenCtrl,
              obscureText: _obscureToken,
              decoration: InputDecoration(
                labelText: 'Client Bearer Token',
                suffixIcon: IconButton(
                  onPressed: () =>
                      setState(() => _obscureToken = !_obscureToken),
                  icon: Icon(
                    _obscureToken ? Icons.visibility : Icons.visibility_off,
                    color: AppTheme.textSecondary,
                  ),
                ),
              ),
              validator: (v) => (v ?? '').trim().isEmpty
                  ? 'Bearer token is required'
                  : null,
            ),
            const SizedBox(height: 14),
            TextFormField(
              controller: _userCtrl,
              decoration: const InputDecoration(labelText: 'User ID'),
            ),
            const SizedBox(height: 14),
            TextFormField(
              controller: _deviceIdCtrl,
              decoration: const InputDecoration(labelText: 'Device ID'),
            ),
            const SizedBox(height: 14),
            TextFormField(
              controller: _deviceNameCtrl,
              decoration: const InputDecoration(labelText: 'Device Name'),
            ),
            const SizedBox(height: 18),
            ElevatedButton(
              onPressed: state.isBusy ? null : _save,
              child: Text(state.isBusy ? 'Saving…' : 'Save & Register Device'),
            ),
            const SizedBox(height: 10),
            OutlinedButton(
              onPressed: () {
                _tokenCtrl.clear();
                controller.clearCredentials();
              },
              style: OutlinedButton.styleFrom(
                foregroundColor: AppTheme.danger,
                side: const BorderSide(color: AppTheme.border),
                minimumSize: const Size.fromHeight(46),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
              ),
              child: const Text('Clear Stored Auth Token'),
            ),
            const SizedBox(height: 20),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Permissions & Troubleshooting',
                      style: TextStyle(
                        color: AppTheme.textPrimary,
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Text(
                      'Microphone: ${state.micGranted ? "Granted" : "Not Granted"}',
                      style: const TextStyle(
                          color: AppTheme.textSecondary, fontSize: 13),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      'Backend Health: ${state.backendHealthy ? "OK" : "Offline / Unreachable"}',
                      style: const TextStyle(
                          color: AppTheme.textSecondary, fontSize: 13),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      'PC Bridge: ${state.bridgeOnline ? "Online" : "Offline"} • Antigravity: ${state.antigravityReady ? "Ready" : "Unavailable"}',
                      style: const TextStyle(
                          color: AppTheme.textSecondary, fontSize: 13),
                    ),
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton(
                            onPressed: controller.requestMicPermission,
                            style: OutlinedButton.styleFrom(
                              foregroundColor: AppTheme.textPrimary,
                              side: const BorderSide(color: AppTheme.border),
                            ),
                            child: const Text('Request Mic'),
                          ),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: OutlinedButton(
                            onPressed: openAppSettings,
                            style: OutlinedButton.styleFrom(
                              foregroundColor: AppTheme.textPrimary,
                              side: const BorderSide(color: AppTheme.border),
                            ),
                            child: const Text('App Settings'),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
