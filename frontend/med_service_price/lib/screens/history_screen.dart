import 'package:flutter/material.dart';
import 'package:fl_chart/fl_chart.dart';
import 'package:intl/intl.dart';
import '../services/api_service.dart';

class HistoryScreen extends StatefulWidget {
  final String serviceId;
  const HistoryScreen({super.key, required this.serviceId});

  @override
  State<HistoryScreen> createState() => _HistoryScreenState();
}

class _HistoryScreenState extends State<HistoryScreen> {
  final ApiService _apiService = ApiService();

  bool _isLoading = true;
  String? _error;
  Map<String, dynamic>? _historyData;
  List<Map<String, dynamic>> _historyList = [];

  @override
  void initState() {
    super.initState();
    _fetchHistory();
  }

  Future<void> _fetchHistory() async {
    try {
      final data = await _apiService.getServiceHistory(widget.serviceId);
      final list = List<Map<String, dynamic>>.from(data['history'] ?? []);
      
      // Sort history chronologically (oldest to newest) for chart plotting
      list.sort((a, b) {
        final dateA = DateTime.parse(a['parsed_at']);
        final dateB = DateTime.parse(b['parsed_at']);
        return dateA.compareTo(dateB);
      });

      setState(() {
        _historyData = data;
        _historyList = list;
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = 'Не удалось загрузить историю цен';
        _isLoading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    if (_isLoading) {
      return const Scaffold(
        body: Center(child: CircularProgressIndicator()),
      );
    }

    if (_error != null || _historyData == null) {
      return Scaffold(
        appBar: AppBar(title: const Text('Ошибка')),
        body: Center(child: Text(_error ?? 'Неизвестная ошибка')),
      );
    }

    final String rawName = _historyData!['raw_name'] ?? '';
    final String normName = _historyData!['norm_name'] ?? '';
    final String clinicName = _historyData!['clinic_name'] ?? '';

    // Create chart spots
    final List<FlSpot> spots = [];
    for (int i = 0; i < _historyList.length; i++) {
      final double price = double.tryParse(_historyList[i]['price_kzt']?.toString() ?? '0') ?? 0.0;
      spots.add(FlSpot(i.toDouble(), price));
    }

    return Scaffold(
      appBar: AppBar(
        title: const Text('История изменения цены'),
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Header Information
            Text(
              normName.isNotEmpty ? normName : rawName,
              style: theme.textTheme.headlineSmall?.copyWith(fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 6),
            Text(
              'Клиника: $clinicName',
              style: theme.textTheme.titleMedium?.copyWith(color: Colors.blueGrey),
            ),
            const SizedBox(height: 24),

            // 1. fl_chart Section
            if (spots.length < 2)
              Container(
                height: 200,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: Colors.grey[100],
                  borderRadius: BorderRadius.circular(12),
                ),
                child: const Text('История изменения цены пока отсутствует (зафиксировано только одно значение).'),
              )
            else ...[
              Text(
                'График динамики стоимости (₸)',
                style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.bold, color: Colors.grey[700]),
              ),
              const SizedBox(height: 16),
              AspectRatio(
                aspectRatio: 1.5,
                child: Padding(
                  padding: const EdgeInsets.only(right: 16.0, top: 10.0),
                  child: LineChart(
                    LineChartData(
                      gridData: const FlGridData(show: true, drawVerticalLine: false),
                      titlesData: FlTitlesData(
                        rightTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
                        topTitles: const AxisTitles(sideTitles: SideTitles(showTitles: false)),
                        bottomTitles: AxisTitles(
                          sideTitles: SideTitles(
                            showTitles: true,
                            interval: 1.0,
                            getTitlesWidget: (value, meta) {
                              final int idx = value.toInt();
                              if (idx >= 0 && idx < _historyList.length) {
                                final date = DateTime.parse(_historyList[idx]['parsed_at']);
                                return Padding(
                                  padding: const EdgeInsets.only(top: 8.0),
                                  child: Text(
                                    DateFormat('dd.MM').format(date),
                                    style: const TextStyle(fontSize: 10, color: Colors.grey),
                                  ),
                                );
                              }
                              return const SizedBox();
                            },
                          ),
                        ),
                      ),
                      borderData: FlBorderData(
                        show: true,
                        border: Border(
                          bottom: BorderSide(color: theme.dividerColor, width: 1),
                          left: BorderSide(color: theme.dividerColor, width: 1),
                        ),
                      ),
                      lineBarsData: [
                        LineChartBarData(
                          spots: spots,
                          isCurved: true,
                          color: theme.colorScheme.primary,
                          barWidth: 3,
                          isStrokeCapRound: true,
                          dotData: const FlDotData(show: true),
                          belowBarData: BarAreaData(
                            show: true,
                            color: theme.colorScheme.primary.withOpacity(0.15),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],

            const SizedBox(height: 32),

            // 2. Timeline List View
            Text(
              'Записи изменений цен',
              style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 12),

            ListView.builder(
              shrinkWrap: true,
              physics: const NeverScrollableScrollPhysics(),
              // Show newest first in list view
              itemCount: _historyList.length,
              itemBuilder: (context, index) {
                // Reverse list index for newest first
                final item = _historyList[_historyList.length - 1 - index];
                final double price = double.tryParse(item['price_kzt']?.toString() ?? '0') ?? 0.0;
                final bool isActive = item['is_active'] ?? false;
                final date = DateTime.parse(item['parsed_at']);
                final dateStr = DateFormat('dd.MM.yyyy HH:mm').format(date);

                return Card(
                  margin: const EdgeInsets.symmetric(vertical: 4.0),
                  child: ListTile(
                    leading: Icon(
                      isActive ? Icons.check_circle : Icons.history,
                      color: isActive ? Colors.green : Colors.grey,
                    ),
                    title: Text(
                      '${price.toInt()} ₸',
                      style: TextStyle(
                        fontWeight: FontWeight.bold,
                        color: isActive ? theme.colorScheme.primary : Colors.grey[700],
                      ),
                    ),
                    subtitle: Text('Время парсинга: $dateStr'),
                    trailing: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                      decoration: BoxDecoration(
                        color: isActive ? Colors.green[50] : Colors.grey[100],
                        borderRadius: BorderRadius.circular(4),
                      ),
                      child: Text(
                        isActive ? 'Актуальная' : 'Архивная',
                        style: TextStyle(
                          color: isActive ? Colors.green[800] : Colors.grey[600],
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
          ],
        ),
      ),
    );
  }
}
