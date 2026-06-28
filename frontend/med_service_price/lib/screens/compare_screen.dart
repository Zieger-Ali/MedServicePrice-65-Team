import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../providers/app_state.dart';
import '../services/api_service.dart';

class CompareScreen extends StatefulWidget {
  const CompareScreen({super.key});

  @override
  State<CompareScreen> createState() => _CompareScreenState();
}

class _CompareScreenState extends State<CompareScreen> {
  final ApiService _apiService = ApiService();
  
  bool _isLoading = true;
  String? _error;
  List<String> _serviceNames = [];
  List<Map<String, dynamic>> _clinics = [];

  @override
  void initState() {
    super.initState();
    _loadComparisonData();
  }

  Future<void> _loadComparisonData() async {
    final appState = Provider.of<AppState>(context, listen: false);
    final ids = appState.comparisonList.map((item) => item['id'] as String).toList();

    try {
      final data = await _apiService.compareServices(ids);
      setState(() {
        _serviceNames = List<String>.from(data['compared_services'] ?? []);
        _clinics = List<Map<String, dynamic>>.from(data['clinics'] ?? []);
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = 'Не удалось загрузить таблицу сравнения';
        _isLoading = false;
      });
    }
  }

  /// Helper to get service price for a specific clinic and service name
  double? _findPriceForService(Map<String, dynamic> clinic, String serviceName) {
    final services = List<Map<String, dynamic>>.from(clinic['services'] ?? []);
    for (final s in services) {
      final name = s['norm_name'] ?? s['raw_name'] ?? '';
      if (name == serviceName) {
        return double.tryParse(s['price_kzt']?.toString() ?? '');
      }
    }
    return null;
  }

  /// Helper to find minimum price across all clinics for a service name
  double? _findMinPrice(String serviceName) {
    double? minVal;
    for (final c in _clinics) {
      final price = _findPriceForService(c, serviceName);
      if (price != null) {
        if (minVal == null || price < minVal) {
          minVal = price;
        }
      }
    }
    return minVal;
  }

  Widget _buildClinicCompareCard(Map<String, dynamic> clinic, ThemeData theme, AppState appState) {
    final String clinicName = clinic['clinic_name'] ?? 'Клиника';
    final String city = clinic['city'] ?? 'Город';

    return Card(
      elevation: 3,
      shadowColor: Colors.black.withValues(alpha: 0.08),
      color: Colors.white,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
      child: Container(
        width: 300,
        margin: const EdgeInsets.only(right: 12),
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Header Clinic Info
            Text(
              clinicName,
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.bold,
                color: Color(0xFF212121),
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
            ),
            const SizedBox(height: 4),
            Row(
              children: [
                const Icon(Icons.location_on_outlined, size: 14, color: Colors.grey),
                const SizedBox(width: 4),
                Text(
                  city,
                  style: TextStyle(color: Colors.grey[600], fontSize: 13),
                ),
              ],
            ),
            const SizedBox(height: 12),
            const Divider(),
            const SizedBox(height: 8),
            // Scrollable list of compared services
            Expanded(
              child: ListView.builder(
                itemCount: _serviceNames.length,
                itemBuilder: (context, idx) {
                  final sName = _serviceNames[idx];
                  final price = _findPriceForService(clinic, sName);
                  final minPrice = _findMinPrice(sName);
                  final isMin = price != null && minPrice != null && price == minPrice;

                  return Padding(
                    padding: const EdgeInsets.symmetric(vertical: 8.0),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          sName,
                          style: TextStyle(
                            fontSize: 13,
                            color: Colors.grey[850],
                            fontWeight: FontWeight.w500,
                          ),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                        const SizedBox(height: 6),
                        Row(
                          mainAxisAlignment: MainAxisAlignment.spaceBetween,
                          children: [
                            Text(
                              price != null ? '${price.toInt()} ₸' : '—',
                              style: TextStyle(
                                fontSize: 15,
                                fontWeight: isMin ? FontWeight.bold : FontWeight.normal,
                                color: isMin ? Colors.green : Colors.grey[700],
                              ),
                            ),
                            if (isMin)
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                                decoration: BoxDecoration(
                                  color: Colors.green.withValues(alpha: 0.12),
                                  borderRadius: BorderRadius.circular(4),
                                ),
                                child: const Text(
                                  'Выгодно 🔥',
                                  style: TextStyle(
                                    color: Colors.green,
                                    fontSize: 10,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                              ),
                          ],
                        ),
                        const SizedBox(height: 4),
                        Divider(color: Colors.grey[100], thickness: 0.5),
                      ],
                    ),
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final appState = Provider.of<AppState>(context);
    final theme = Theme.of(context);

    return Scaffold(
      backgroundColor: const Color(0xFFF5F5F5),
      appBar: AppBar(
        title: const Text('Сравнение цен'),
        actions: [
          TextButton.icon(
            icon: const Icon(Icons.delete_sweep, color: Colors.redAccent),
            label: const Text(
              'Очистить',
              style: TextStyle(color: Colors.redAccent, fontWeight: FontWeight.bold),
            ),
            onPressed: () {
              appState.clearComparison();
              Navigator.pop(context);
            },
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: _isLoading
          ? const Center(child: CircularProgressIndicator())
          : _error != null
              ? Center(child: Text(_error!))
              : _serviceNames.isEmpty
                  ? const Center(child: Text('Нет данных для сравнения.'))
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Padding(
                          padding: const EdgeInsets.all(16.0),
                          child: Text(
                            'Сравниваемый список (${_clinics.length} клиник)',
                            style: theme.textTheme.titleMedium?.copyWith(
                              fontWeight: FontWeight.bold,
                              color: const Color(0xFF212121),
                            ),
                          ),
                        ),
                        Expanded(
                          child: ListView.builder(
                            scrollDirection: Axis.horizontal,
                            padding: const EdgeInsets.symmetric(horizontal: 16.0),
                            itemCount: _clinics.length,
                            itemBuilder: (context, index) {
                              return _buildClinicCompareCard(_clinics[index], theme, appState);
                            },
                          ),
                        ),
                        const SizedBox(height: 16),
                      ],
                    ),
    );
  }
}

