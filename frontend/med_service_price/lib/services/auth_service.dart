import 'dart:convert';
import 'package:http/http.dart' as http;

/// Auth service: register, login, get profile, logout.
class AuthService {
  static const String baseUrl = 'http://localhost:8000';

  static String? _token;
  static Map<String, dynamic>? _cachedUser;

  String? get token => _token;
  bool get isLoggedIn => _token != null && _token!.isNotEmpty;

  Future<Map<String, dynamic>> register({
    required String name,
    required String email,
    required String password,
  }) async {
    final uri = Uri.parse('${baseUrl}/api/v1/auth/register');
    final response = await http.post(
      uri,
      headers: {'Content-Type': 'application/json'},
      body: json.encode({'name': name, 'email': email, 'password': password}),
    );
    final data = json.decode(utf8.decode(response.bodyBytes));
    if (response.statusCode == 200 || response.statusCode == 201) {
      _token = data['access_token'] as String?;
      _cachedUser = Map<String, dynamic>.from(data['user'] ?? {});
      return {'success': true, 'user': _cachedUser};
    }
    return {'success': false, 'error': data['detail'] ?? 'Ошибка регистрации'};
  }

  Future<Map<String, dynamic>> login({
    required String email,
    required String password,
  }) async {
    final uri = Uri.parse('${baseUrl}/api/v1/auth/login');
    final response = await http.post(
      uri,
      headers: {'Content-Type': 'application/json'},
      body: json.encode({'email': email, 'password': password}),
    );
    final data = json.decode(utf8.decode(response.bodyBytes));
    if (response.statusCode == 200) {
      _token = data['access_token'] as String?;
      _cachedUser = Map<String, dynamic>.from(data['user'] ?? {});
      return {'success': true, 'user': _cachedUser};
    }
    return {'success': false, 'error': data['detail'] ?? 'Неверный email или пароль'};
  }

  Future<Map<String, dynamic>?> getProfile() async {
    if (_token == null) return null;
    try {
      final uri = Uri.parse('${baseUrl}/api/v1/auth/me');
      final tok = _token ?? '';
      final response = await http.get(
        uri,
        headers: {
          'Authorization': 'Bearer $tok',
          'Content-Type': 'application/json',
        },
      );
      if (response.statusCode == 200) {
        final data = json.decode(utf8.decode(response.bodyBytes));
        _cachedUser = Map<String, dynamic>.from(data);
        return _cachedUser;
      }
    } catch (_) {}
    return _cachedUser;
  }

  void logout() {
    _token = null;
    _cachedUser = null;
  }

  Map<String, dynamic>? get cachedUser => _cachedUser;
}
