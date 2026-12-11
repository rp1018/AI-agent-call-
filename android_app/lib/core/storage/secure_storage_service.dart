import 'dart:io';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:uuid/uuid.dart';

import '../config/app_config.dart';

abstract class KeyValueSecureStore {
  Future<String?> read(String key);
  Future<void> write(String key, String value);
  Future<void> delete(String key);
}

class FlutterKeyValueSecureStore implements KeyValueSecureStore {
  final FlutterSecureStorage _storage;

  FlutterKeyValueSecureStore({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  @override
  Future<String?> read(String key) => _storage.read(key: key);

  @override
  Future<void> write(String key, String value) =>
      _storage.write(key: key, value: value);

  @override
  Future<void> delete(String key) => _storage.delete(key: key);
}

class SecureStorageService {
  static const _keyBackendUrl = 'rp_call_backend_url';
  static const _keyApiToken = 'rp_call_api_auth_token';
  static const _keyUserId = 'rp_call_user_id';
  static const _keyDeviceId = 'rp_call_device_id';
  static const _keyDeviceName = 'rp_call_device_name';

  final KeyValueSecureStore _store;

  SecureStorageService({KeyValueSecureStore? store})
      : _store = store ?? FlutterKeyValueSecureStore();

  Future<AppConfig> loadConfig() async {
    final backendUrl = (await _store.read(_keyBackendUrl)) ?? '';
    final apiToken = (await _store.read(_keyApiToken)) ?? '';
    final userId = (await _store.read(_keyUserId)) ?? 'rp-owner';
    var deviceId = await _store.read(_keyDeviceId);
    var deviceName = await _store.read(_keyDeviceName);

    if (deviceId == null || deviceId.trim().isEmpty) {
      deviceId = 'android-${const Uuid().v4().substring(0, 8)}';
      await _store.write(_keyDeviceId, deviceId);
    }

    if (deviceName == null || deviceName.trim().isEmpty) {
      deviceName = await _detectDeviceName();
      await _store.write(_keyDeviceName, deviceName);
    }

    return AppConfig(
      backendUrl: backendUrl,
      apiAuthToken: apiToken,
      userId: userId,
      deviceId: deviceId,
      deviceName: deviceName,
    );
  }

  Future<void> saveConfig(AppConfig config) async {
    await _store.write(_keyBackendUrl, config.normalizedBaseUrl);
    await _store.write(_keyApiToken, config.apiAuthToken.trim());
    await _store.write(
      _keyUserId,
      config.userId.trim().isEmpty ? 'rp-owner' : config.userId.trim(),
    );
    await _store.write(_keyDeviceId, config.deviceId.trim());
    await _store.write(_keyDeviceName, config.deviceName.trim());
  }

  Future<void> clearAuthToken() async {
    await _store.delete(_keyApiToken);
  }

  Future<String> _detectDeviceName() async {
    try {
      if (Platform.isAndroid) {
        final info = await DeviceInfoPlugin().androidInfo;
        final brand = info.brand.trim();
        final model = info.model.trim();
        if (model.toLowerCase().startsWith(brand.toLowerCase())) {
          return model;
        }
        return '$brand $model'.trim();
      }
    } catch (_) {}
    return 'Android Phone';
  }
}
