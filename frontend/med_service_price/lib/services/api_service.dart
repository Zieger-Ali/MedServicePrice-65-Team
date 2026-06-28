import 'dart:convert';
import 'package:http/http.dart' as http;

class ApiService {
  // 10.0.2.2 is the special Android Emulator loopback IP to access the host's localhost (8000).
  // Use http://localhost:8000 for Web/iOS emulator.
  static String baseUrl = 'http://localhost:8000';

  /// GET /api/v1/search/autocomplete
  Future<List<Map<String, dynamic>>> getAutocomplete(String query) async {
    if (query.length < 2) return [];
    try {
      final url = Uri.parse('$baseUrl/api/v1/search/autocomplete?q=${Uri.encodeComponent(query)}');
      final response = await http.get(url);
      if (response.statusCode == 200) {
        final data = json.decode(utf8.decode(response.bodyBytes));
        return List<Map<String, dynamic>>.from(data['results'] ?? []);
      }
    } catch (e) {
      print('Autocomplete API Error: $e');
    }
    return [];
  }

  /// GET /api/v1/search
  Future<List<Map<String, dynamic>>> searchServices({
    String? q,
    String? city,
    String? category,
    double? minPrice,
    double? maxPrice,
    String sortBy = 'price_asc',
    int limit = 200,
  }) async {
    try {
      final queryParams = <String, String>{};
      if (q != null && q.trim().isNotEmpty) queryParams['q'] = q;
      if (city != null && city.isNotEmpty) queryParams['city'] = city;
      if (category != null && category.isNotEmpty) queryParams['category'] = category;
      if (minPrice != null) queryParams['min_price'] = minPrice.toInt().toString();
      if (maxPrice != null) queryParams['max_price'] = maxPrice.toInt().toString();
      queryParams['sort_by'] = sortBy;
      queryParams['limit'] = limit.toString();

      final uri = Uri.parse('$baseUrl/api/v1/search').replace(queryParameters: queryParams);
      final response = await http.get(uri);
      
      if (response.statusCode == 200) {
        final decoded = json.decode(utf8.decode(response.bodyBytes));
        return List<Map<String, dynamic>>.from(decoded);
      } else {
        throw Exception('API Server returned status code: ${response.statusCode}');
      }
    } catch (e) {
      print('Search API Error: $e');
      rethrow;
    }
  }

  /// GET /api/v1/clinics/{clinic_id}
  Future<Map<String, dynamic>> getClinicDetails(String clinicId) async {
    try {
      final url = Uri.parse('$baseUrl/api/v1/clinics/$clinicId');
      final response = await http.get(url);
      if (response.statusCode == 200) {
        return Map<String, dynamic>.from(json.decode(utf8.decode(response.bodyBytes)));
      } else {
        throw Exception('Failed to load clinic: ${response.statusCode}');
      }
    } catch (e) {
      print('Clinic Details API Error: $e');
      rethrow;
    }
  }

  /// GET /api/v1/services/{service_id}/history
  Future<Map<String, dynamic>> getServiceHistory(String serviceId) async {
    try {
      final url = Uri.parse('$baseUrl/api/v1/services/$serviceId/history');
      final response = await http.get(url);
      if (response.statusCode == 200) {
        return Map<String, dynamic>.from(json.decode(utf8.decode(response.bodyBytes)));
      } else {
        throw Exception('Failed to load price history: ${response.statusCode}');
      }
    } catch (e) {
      print('Price History API Error: $e');
      rethrow;
    }
  }

  /// GET /api/v1/compare
  Future<Map<String, dynamic>> compareServices(List<String> serviceIds) async {
    if (serviceIds.isEmpty) return {'compared_services': [], 'clinics': []};
    try {
      final queryBuffer = StringBuffer();
      for (int i = 0; i < serviceIds.length; i++) {
        queryBuffer.write('service_ids=${serviceIds[i]}');
        if (i < serviceIds.length - 1) queryBuffer.write('&');
      }
      
      final url = Uri.parse('$baseUrl/api/v1/compare?$queryBuffer');
      final response = await http.get(url);
      if (response.statusCode == 200) {
        return Map<String, dynamic>.from(json.decode(utf8.decode(response.bodyBytes)));
      } else {
        throw Exception('Failed to compare services: ${response.statusCode}');
      }
    } catch (e) {
      print('Comparison API Error: $e');
      rethrow;
    }
  }
}
