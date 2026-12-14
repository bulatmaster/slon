import 'dart:io';

const _routeFields = ['host', 'port', 'jumpHost', 'jumpPort', 'jumpUser', 'jumpFingerprint'];

Map<String, dynamic>? _validRelay(Object? value) {
  if (value is! Map || value.keys.any((key) => key is! String)) return null;
  final route = Map<String, dynamic>.from(value);
  final host = route['host'], jump = route['jumpHost'], user = route['jumpUser'];
  int? readPort(Object? value) => value is int ? value : value is String ? int.tryParse(value) : null;
  final port = readPort(route['port']), jumpPort = readPort(route['jumpPort'] ?? 22);
  final fingerprint = route['jumpFingerprint'];
  bool validHost(Object? value) => value is String && value.isNotEmpty && value.length <= 253 &&
      !value.contains(RegExp(r'[\s/]'));
  if (!validHost(host) || !validHost(jump) || user is! String || user.isEmpty ||
      user.length > 128 || user.contains(RegExp(r'[\s/]')) ||
      port == null || port < 1 || port > 65535 || jumpPort == null || jumpPort < 1 || jumpPort > 65535 ||
      fingerprint is! String || !RegExp(r'^SHA256:[A-Za-z0-9+/]{43}$').hasMatch(fingerprint)) {
    return null;
  }
  return {for (final field in _routeFields) field: route[field], 'port': port, 'jumpPort': jumpPort};
}

bool _sameRoute(Map<String, dynamic> a, Map<String, dynamic> b) =>
    _routeFields.every((field) => a[field] == b[field]);

/// Try older pinned relays on connection failures, never on a key mismatch.
class PhoneHostKeyMismatch implements Exception {
  @override
  String toString() => 'Отпечаток SSH-сервера не совпадает';
}

class PhoneRouteCancelled implements Exception {}

Future<T> tryPhoneRelays<T>(List<Map<String, dynamic>> routes,
    Future<T> Function(Map<String, dynamic>) connect) async {
  if (routes.isEmpty) throw StateError('Нет маршрута через сервер');
  for (var index = 0; index < routes.length; index++) {
    try {
      return await connect(routes[index]);
    } on PhoneHostKeyMismatch {
      rethrow;
    } on PhoneRouteCancelled {
      rethrow;
    } catch (_) {
      if (index == routes.length - 1) rethrow;
    }
  }
  throw StateError('Нет маршрута через сервер');
}

List<Map<String, dynamic>> phoneRelayRoutes(Map<String, dynamic> profile) {
  final routes = <Map<String, dynamic>>[];
  void add(Object? value) {
    final route = _validRelay(value);
    if (route != null && !routes.any((existing) => _sameRoute(existing, route))) routes.add(route);
  }
  add(profile);
  final previous = profile['relayFallbacks'];
  if (previous is List) {
    for (final item in previous.take(3)) { add(item); }
  }
  return routes;
}

/// Merge only public routing fields supplied by the authenticated host.
Map<String, dynamic>? mergePhoneRoute(Map<String, dynamic> profile, Object? value) {
  if (value is! Map || value.keys.any((key) => key is! String)) return null;
  final route = Map<String, dynamic>.from(value);
  final port = route['port'], jumpPort = route['jumpPort'];
  final host = route['jumpHost'], fingerprint = route['jumpFingerprint'];
  if (route['host'] != '127.0.0.1' || route['jumpUser'] != 'slon-relay' ||
      host is! String || host.isEmpty || host.length > 253 || host.contains(RegExp(r'[\s/]')) ||
      fingerprint is! String || !RegExp(r'^SHA256:[A-Za-z0-9+/]{43}$').hasMatch(fingerprint) ||
      port is! int || port < 1 || port > 65535 ||
      jumpPort is! int || jumpPort < 1 || jumpPort > 65535) {
    return null;
  }
  if (_routeFields.every((field) => profile[field] == route[field])) return null;
  final oldRoutes = phoneRelayRoutes(profile).where((old) => !_sameRoute(old, route)).take(3).toList();
  return {...profile, for (final field in _routeFields) field: route[field], 'relayFallbacks': oldRoutes};
}

/// Update only a unique or already selected local address from the SSH host.
Map<String, dynamic>? mergePhoneLocal(Map<String, dynamic> profile, Object? value) {
  if (value is! Map || value['port'] != 2223 || value['addresses'] is! List) return null;
  final addresses = value['addresses'] as List;
  if (addresses.isEmpty || addresses.length > 16) return null;
  final normalized = <String>{};
  for (final item in addresses) {
    if (item is! String) return null;
    final ip = InternetAddress.tryParse(item);
    if (ip == null || ip.type != InternetAddressType.IPv4 || ip.isLoopback || ip.isMulticast ||
        ip.address == '0.0.0.0' || ip.address != item) {
      return null;
    }
    normalized.add(ip.address);
  }
  final old = profile['localHost'];
  final host = old is String && normalized.contains(old)
      ? old : normalized.length == 1 ? normalized.single : null;
  if (host == null) return null;
  final candidate = value['hostname'];
  final hostname = candidate is String &&
      RegExp(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local$').hasMatch(candidate)
      ? candidate : profile['localHostname'];
  if (host == old && profile['addressRecoveryPort'] == 2223 && hostname == profile['localHostname']) return null;
  return {...profile, 'localHost': host, 'addressRecoveryPort': 2223,
    'localHostname': ?hostname};
}
