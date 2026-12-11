class AppConfig {
  final String backendUrl;
  final String apiAuthToken;
  final String userId;
  final String deviceId;
  final String deviceName;

  const AppConfig({
    required this.backendUrl,
    required this.apiAuthToken,
    required this.userId,
    required this.deviceId,
    required this.deviceName,
  });

  bool get isConfigured =>
      backendUrl.trim().isNotEmpty &&
      apiAuthToken.trim().isNotEmpty &&
      deviceId.trim().isNotEmpty;

  String get normalizedBaseUrl {
    final trimmed = backendUrl.trim();
    if (trimmed.endsWith('/')) {
      return trimmed.substring(0, trimmed.length - 1);
    }
    return trimmed;
  }

  AppConfig copyWith({
    String? backendUrl,
    String? apiAuthToken,
    String? userId,
    String? deviceId,
    String? deviceName,
  }) {
    return AppConfig(
      backendUrl: backendUrl ?? this.backendUrl,
      apiAuthToken: apiAuthToken ?? this.apiAuthToken,
      userId: userId ?? this.userId,
      deviceId: deviceId ?? this.deviceId,
      deviceName: deviceName ?? this.deviceName,
    );
  }
}
