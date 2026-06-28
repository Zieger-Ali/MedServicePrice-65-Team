import 'package:flutter/material.dart';
import '../services/api_service.dart';
import '../services/auth_service.dart';

class AppState extends ChangeNotifier {
  final ApiService _apiService = ApiService();
  final AuthService _authService = AuthService();

  // ──────────────────────────── Search Results & States ────────────────────
  List<Map<String, dynamic>> _searchResults = [];
  List<Map<String, dynamic>> get searchResults => _searchResults;

  bool _isLoading = false;
  bool get isLoading => _isLoading;

  String? _errorMessage;
  String? get errorMessage => _errorMessage;

  // ──────────────────────────── Filter States ───────────────────────────────
  String _searchQuery = '';
  String get searchQuery => _searchQuery;

  String? _selectedCity = 'Almaty';
  String? get selectedCity => _selectedCity;

  String? _selectedCategory;
  String? get selectedCategory => _selectedCategory;

  double _minPrice = 0;
  double get minPrice => _minPrice;

  double _maxPrice = 50000;
  double get maxPrice => _maxPrice;

  String _sortBy = 'price_asc';
  String get sortBy => _sortBy;

  // ──────────────────────────── Comparison State ────────────────────────────
  final List<Map<String, dynamic>> _comparisonList = [];
  List<Map<String, dynamic>> get comparisonList => _comparisonList;

  // ──────────────────────────── Search & Compare History ─────────────────────
  final List<String> searchHistory = [];
  final List<String> compareHistory = [];

  // ──────────────────────────── Auth State ─────────────────────────────────
  bool _isLoggedIn = false;
  bool get isLoggedIn => _isLoggedIn;

  Map<String, dynamic>? _currentUser;
  Map<String, dynamic>? get currentUser => _currentUser;

  String get userName => _currentUser?['name'] as String? ?? 'Гость';
  String get userEmail => _currentUser?['email'] as String? ?? '';
  String get userInitials {
    final name = userName;
    final parts = name.trim().split(' ');
    if (parts.length >= 2) {
      return '${parts[0][0]}${parts[1][0]}'.toUpperCase();
    }
    return name.isNotEmpty ? name[0].toUpperCase() : '?';
  }

  // ──────────────────────────── User Statistics ─────────────────────────────
  int get savedCount => _savedServices.length;
  int _searchCount = 0;
  int get searchCount => _searchCount;
  int _compareCount = 0;
  int get compareCount => _compareCount;

  // ──────────────────────────── Saved Services ──────────────────────────────
  final List<Map<String, dynamic>> _savedServices = [];
  List<Map<String, dynamic>> get savedServices => List.unmodifiable(_savedServices);

  bool isSaved(String serviceId) =>
      _savedServices.any((s) => s['id'] == serviceId);

  void toggleSave(Map<String, dynamic> service) {
    final id = service['id'] as String? ?? '';
    if (isSaved(id)) {
      _savedServices.removeWhere((s) => s['id'] == id);
    } else {
      _savedServices.add(service);
    }
    notifyListeners();
  }

  // ──────────────────────────── Seed Lists ─────────────────────────────────
  final List<String> cities = ['Almaty', 'Astana', 'Shymkent', 'Karaganda', 'Aktobe'];
  final List<String> categories = ['Лабораторная диагностика', 'УЗИ', 'Приемы врачей'];

  // ──────────────────────────── Auth Methods ────────────────────────────────
  Future<Map<String, dynamic>> login(String email, String password) async {
    final result = await _authService.login(email: email, password: password);
    if (result['success'] == true) {
      _isLoggedIn = true;
      _currentUser = result['user'] as Map<String, dynamic>?;
      _syncStatsFromUser();
      notifyListeners();
    }
    return result;
  }

  Future<Map<String, dynamic>> register(String name, String email, String password) async {
    final result = await _authService.register(name: name, email: email, password: password);
    if (result['success'] == true) {
      _isLoggedIn = true;
      _currentUser = result['user'] as Map<String, dynamic>?;
      _syncStatsFromUser();
      notifyListeners();
    }
    return result;
  }

  void logout() {
    _authService.logout();
    _isLoggedIn = false;
    _currentUser = null;
    _searchCount = 0;
    _compareCount = 0;
    notifyListeners();
  }

  Future<void> refreshProfile() async {
    final profile = await _authService.getProfile();
    if (profile != null) {
      _currentUser = profile;
      _syncStatsFromUser();
      notifyListeners();
    }
  }

  void _syncStatsFromUser() {
    if (_currentUser != null) {
      _searchCount = (_currentUser!['search_count'] as int?) ?? _searchCount;
      _compareCount = (_currentUser!['compare_count'] as int?) ?? _compareCount;
    }
  }

  // ──────────────────────────── Search & Filter Methods ─────────────────────
  void setSearchQuery(String query) {
    _searchQuery = query;
    if (query.trim().isNotEmpty) {
      searchHistory.insert(0, 'Поиск: "$query"');
    }
    notifyListeners();
    fetchResults();
  }

  void setCity(String? city) {
    _selectedCity = city;
    notifyListeners();
    fetchResults();
  }

  void setCategory(String? category) {
    _selectedCategory = category;
    notifyListeners();
    fetchResults();
  }

  void setPriceRange(double min, double max) {
    _minPrice = min;
    _maxPrice = max;
    notifyListeners();
  }

  void applyPriceFilter() {
    fetchResults();
  }

  void setSortBy(String sorting) {
    _sortBy = sorting;
    notifyListeners();
    fetchResults();
  }

  // ──────────────────────────── Comparison Actions ──────────────────────────
  bool isInComparison(String serviceId) =>
      _comparisonList.any((item) => item['id'] == serviceId);

  void toggleComparison(Map<String, dynamic> service) {
    final id = service['id'] as String;
    final String name = service['norm_name'] ?? service['raw_name'] ?? 'Услуга';
    final String clinic = (service['clinic'] as Map?)?['name'] ?? 'Клиника';

    if (isInComparison(id)) {
      _comparisonList.removeWhere((item) => item['id'] == id);
      compareHistory.insert(0, 'Удалено: $name ($clinic)');
    } else {
      if (_comparisonList.length >= 4) return;
      _comparisonList.add(service);
      _compareCount++;
      compareHistory.insert(0, 'Сравнение: $name ($clinic)');
    }
    notifyListeners();
  }

  void clearComparison() {
    _comparisonList.clear();
    compareHistory.insert(0, 'Очищено сравнение');
    notifyListeners();
  }

  // ──────────────────────────── Fetch from API ──────────────────────────────
  Future<void> fetchResults() async {
    _isLoading = true;
    _errorMessage = null;
    notifyListeners();

    try {
      final results = await _apiService.searchServices(
        q: _searchQuery,
        city: _selectedCity,
        category: _selectedCategory,
        minPrice: _minPrice > 0 ? _minPrice : null,
        maxPrice: _maxPrice < 100000 ? _maxPrice : null,
        sortBy: _sortBy,
      );
      _searchResults = results;
      if (_isLoggedIn) _searchCount++;
    } catch (e) {
      _errorMessage = 'Ошибка загрузки результатов. Проверьте соединение.';
      _searchResults = [];
    } finally {
      _isLoading = false;
      notifyListeners();
    }
  }
}
