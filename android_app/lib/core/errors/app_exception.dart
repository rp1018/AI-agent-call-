class AppException implements Exception {
  final String code;
  final String message;
  final int? statusCode;

  const AppException({
    required this.code,
    required this.message,
    this.statusCode,
  });

  bool get isUnauthorized => statusCode == 401 || code == 'unauthorized';
  bool get isBridgeOffline => statusCode == 503 || code == 'bridge_offline';

  @override
  String toString() => message;
}
