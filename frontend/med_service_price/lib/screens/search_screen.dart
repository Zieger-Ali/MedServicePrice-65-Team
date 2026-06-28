import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:intl/intl.dart';
import '../providers/app_state.dart';
import '../services/api_service.dart';
import 'clinic_detail_screen.dart';
import 'history_screen.dart';
import 'compare_screen.dart';
import 'login_screen.dart';
import 'profile_screen.dart';

class SearchScreen extends StatefulWidget {
  const SearchScreen({super.key});

  @override
  State<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends State<SearchScreen> {
  final ApiService _apiService = ApiService();
  final SearchController _searchController = SearchController();
  final ScrollController _scrollController = ScrollController();
  bool _showBackToTopButton = false;

  @override
  void initState() {
    super.initState();
    _scrollController.addListener(() {
      if (_scrollController.offset > 300) {
        if (!_showBackToTopButton) {
          setState(() {
            _showBackToTopButton = true;
          });
        }
      } else {
        if (_showBackToTopButton) {
          setState(() {
            _showBackToTopButton = false;
          });
        }
      }
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      Provider.of<AppState>(context, listen: false).fetchResults();
    });
  }

  @override
  void dispose() {
    _scrollController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final appState = Provider.of<AppState>(context);
    final theme = Theme.of(context);

    return Scaffold(
      appBar: AppBar(
        title: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Icon(
              Icons.health_and_safety,
              color: Color(0xFF008080), // Teal
              size: 28,
            ),
            const SizedBox(width: 8),
            Text(
              'MedServicePrice.kz',
              style: theme.textTheme.titleLarge?.copyWith(
                fontWeight: FontWeight.bold,
                fontSize: 22,
                letterSpacing: 0.5,
              ),
            ),
          ],
        ),
        actions: [
          // Profile / Login Button
          Consumer<AppState>(
            builder: (ctx, appState, _) {
              final bool isWide = MediaQuery.of(context).size.width > 600;
              if (isWide) {
                return TextButton.icon(
                  onPressed: () {
                    if (appState.isLoggedIn) {
                      Navigator.push(ctx, MaterialPageRoute(builder: (_) => const ProfileScreen()));
                    } else {
                      Navigator.push(ctx, MaterialPageRoute(builder: (_) => const LoginScreen()));
                    }
                  },
                  icon: appState.isLoggedIn
                      ? CircleAvatar(
                          radius: 14,
                          backgroundColor: const Color(0xFF008080),
                          child: Text(
                            appState.userInitials,
                            style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.bold),
                          ),
                        )
                      : const Icon(Icons.person_outline, color: Color(0xFF008080)),
                  label: const Text(
                    'Личный кабинет',
                    style: TextStyle(
                      color: Color(0xFF008080),
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                );
              } else {
                return IconButton(
                  tooltip: appState.isLoggedIn ? appState.userName : 'Личный кабинет',
                  icon: appState.isLoggedIn
                      ? CircleAvatar(
                          radius: 14,
                          backgroundColor: const Color(0xFF008080),
                          child: Text(
                            appState.userInitials,
                            style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.bold),
                          ),
                        )
                      : const Icon(Icons.person_outline, color: Color(0xFF008080)),
                  onPressed: () {
                    if (appState.isLoggedIn) {
                      Navigator.push(ctx, MaterialPageRoute(builder: (_) => const ProfileScreen()));
                    } else {
                      Navigator.push(ctx, MaterialPageRoute(builder: (_) => const LoginScreen()));
                    }
                  },
                );
              }
            },
          ),
          const SizedBox(width: 8),
          // Comparison Button
          Consumer<AppState>(
            builder: (ctx, appState, _) {
              final bool isWide = MediaQuery.of(context).size.width > 600;
              final iconWidget = appState.comparisonList.isNotEmpty
                  ? Badge(
                      label: Text('${appState.comparisonList.length}'),
                      backgroundColor: Colors.redAccent,
                      child: const Icon(Icons.compare_arrows),
                    )
                  : const Icon(Icons.compare_arrows);
              
              if (isWide) {
                return Padding(
                  padding: const EdgeInsets.symmetric(vertical: 8.0, horizontal: 4.0),
                  child: ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF008080), // Teal
                      foregroundColor: Colors.white,
                      elevation: 0,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(8),
                      ),
                      padding: const EdgeInsets.symmetric(horizontal: 12),
                    ),
                    onPressed: () {
                      if (appState.comparisonList.isEmpty) {
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(content: Text('Добавьте услуги к сравнению (макс. 4)')),
                        );
                        return;
                      }
                      Navigator.push(
                        context,
                        MaterialPageRoute(builder: (_) => const CompareScreen()),
                      );
                    },
                    icon: iconWidget,
                    label: const Text(
                      'Сравнение услуг',
                      style: TextStyle(fontWeight: FontWeight.bold),
                    ),
                  ),
                );
              } else {
                return Stack(
                  alignment: Alignment.center,
                  children: [
                    IconButton(
                      icon: const Icon(Icons.compare_arrows, color: Color(0xFF008080)),
                      tooltip: 'Сравнение услуг',
                      onPressed: () {
                        if (appState.comparisonList.isEmpty) {
                          ScaffoldMessenger.of(context).showSnackBar(
                            const SnackBar(content: Text('Добавьте услуги к сравнению (макс. 4)')),
                          );
                          return;
                        }
                        Navigator.push(
                          context,
                          MaterialPageRoute(builder: (_) => const CompareScreen()),
                        );
                      },
                    ),
                    if (appState.comparisonList.isNotEmpty)
                      Positioned(
                        right: 8,
                        top: 8,
                        child: Container(
                          padding: const EdgeInsets.all(4),
                          decoration: const BoxDecoration(
                            color: Colors.redAccent,
                            shape: BoxShape.circle,
                          ),
                          constraints: const BoxConstraints(
                            minWidth: 16,
                            minHeight: 16,
                          ),
                          child: Text(
                            '${appState.comparisonList.length}',
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 10,
                              fontWeight: FontWeight.bold,
                            ),
                            textAlign: TextAlign.center,
                          ),
                        ),
                      ),
                  ],
                );
              }
            },
          ),
          const SizedBox(width: 16),
        ],
      ),
      body: SingleChildScrollView(
        controller: _scrollController,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // 1. High Full-Width Hero Banner (title and subtitle only)
            Container(
              width: double.infinity,
              decoration: const BoxDecoration(
                gradient: LinearGradient(
                  colors: [
                    Color(0xFFE0F2F1),
                    Colors.white,
                  ],
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                ),
              ),
              padding: const EdgeInsets.symmetric(horizontal: 32.0, vertical: 48.0),
              child: Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 1000),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.center,
                    children: [
                      Text(
                        "Заботьтесь о здоровье, а не о ценах",
                        style: theme.textTheme.headlineMedium?.copyWith(
                          fontSize: 32,
                          color: const Color(0xFF212121),
                          fontWeight: FontWeight.bold,
                        ),
                        textAlign: TextAlign.center,
                      ),
                      const SizedBox(height: 16),
                      Text(
                        "MedServicePrice.kz помогает находить самые выгодные предложения в клиниках вашего города. Выберите категорию, введите название услуги, а мы покажем, где сдать анализы или пройти обследование быстрее и дешевле.",
                        style: TextStyle(
                          fontSize: 16,
                          color: Colors.grey[700],
                          height: 1.5,
                        ),
                        textAlign: TextAlign.center,
                      ),
                    ],
                  ),
                ),
              ),
            ),
            
            const SizedBox(height: 64), // Spacious margin between banner and content blocks
            
            // 2. White block content
            Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 1200),
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16.0),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      // City selector and Search bar (horizontal Row on wide screen, Column on mobile)
                      LayoutBuilder(
                        builder: (context, constraints) {
                          final bool isWide = constraints.maxWidth > 650;
                          
                          final citySelector = DropdownButtonFormField<String>(
                            decoration: const InputDecoration(
                              filled: true,
                              fillColor: Colors.white,
                              labelText: 'Ваш город',
                              prefixIcon: Icon(Icons.location_city_outlined, color: Color(0xFF008080)),
                              border: OutlineInputBorder(
                                borderRadius: BorderRadius.all(Radius.circular(12)),
                              ),
                              contentPadding: EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                            ),
                            value: appState.selectedCity,
                            items: appState.cities.map((city) => DropdownMenuItem(value: city, child: Text(city))).toList(),
                            onChanged: (val) => appState.setCity(val),
                          );
                          
                          final searchAnchor = SearchAnchor(
                            searchController: _searchController,
                            builder: (BuildContext context, SearchController controller) {
                              return SearchBar(
                                controller: controller,
                                backgroundColor: const WidgetStatePropertyAll<Color>(Colors.white),
                                elevation: const WidgetStatePropertyAll<double>(2.0),
                                padding: const WidgetStatePropertyAll<EdgeInsets>(
                                  EdgeInsets.symmetric(horizontal: 16.0),
                                ),
                                onTap: () {
                                  controller.openView();
                                },
                                onChanged: (value) {
                                  controller.openView();
                                },
                                leading: const Icon(Icons.search, color: Color(0xFF008080)),
                                hintText: 'Поиск медицинских услуг (например, ОАК, УЗИ)...',
                                trailing: <Widget>[
                                  if (controller.text.isNotEmpty)
                                    IconButton(
                                      onPressed: () {
                                        controller.clear();
                                        appState.setSearchQuery('');
                                      },
                                      icon: const Icon(Icons.clear),
                                    ),
                                ],
                              );
                            },
                            suggestionsBuilder: (BuildContext context, SearchController controller) async {
                              if (controller.text.length < 2) {
                                return [
                                  const ListTile(
                                    title: Text('Введите не менее 2-х символов для поиска'),
                                  )
                                ];
                              }
                              final list = await _apiService.getAutocomplete(controller.text);
                              if (list.isEmpty) {
                                return [
                                  const ListTile(
                                    title: Text('Совпадений в справочнике не найдено'),
                                  )
                                ];
                              }
                              return list.map((item) {
                                final String name = item['name'] ?? '';
                                return ListTile(
                                  title: Text(name),
                                  subtitle: Text(item['category'] ?? ''),
                                  trailing: const Icon(Icons.arrow_outward, size: 16),
                                  onTap: () {
                                    controller.closeView(name);
                                    appState.setSearchQuery(name);
                                  },
                                );
                              });
                            },
                          );
                          
                          if (isWide) {
                            return Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                SizedBox(
                                  width: 260,
                                  child: citySelector,
                                ),
                                const SizedBox(width: 16),
                                Expanded(
                                  child: searchAnchor,
                                ),
                              ],
                            );
                          } else {
                            return Column(
                              children: [
                                citySelector,
                                const SizedBox(height: 16),
                                searchAnchor,
                              ],
                            );
                          }
                        },
                      ),
                      
                      const SizedBox(height: 32),
                      
                      // Main Layout Row containing Sidebar and Results
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          // Filters Sidebar for wide screens
                          if (MediaQuery.of(context).size.width > 800) ...[
                            SizedBox(
                              width: 280,
                              child: _buildFilterPanel(context, appState, showCityFilter: false),
                            ),
                            const SizedBox(width: 32),
                          ],
                          
                          // Search Results list area
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                // Mobile Filter Button (only shown on narrow screens)
                                if (MediaQuery.of(context).size.width <= 800) ...[
                                  ElevatedButton.icon(
                                    onPressed: () {
                                      showModalBottomSheet(
                                        context: context,
                                        isScrollControlled: true,
                                        builder: (_) => FractionallySizedBox(
                                          heightFactor: 0.8,
                                          child: Scaffold(
                                            appBar: AppBar(title: const Text('Фильтры поиска')),
                                            body: _buildFilterPanel(context, appState, showCityFilter: false),
                                          ),
                                        ),
                                      );
                                    },
                                    icon: const Icon(Icons.filter_list),
                                    label: const Text('Фильтры и сортировка'),
                                  ),
                                  const SizedBox(height: 16),
                                ],
                                
                                // Results Count header
                                Row(
                                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                  children: [
                                    Text(
                                      'Найдено предложений: ${appState.searchResults.length}',
                                      style: theme.textTheme.titleMedium?.copyWith(
                                        fontWeight: FontWeight.bold,
                                      ),
                                    ),
                                    DropdownButton<String>(
                                      value: appState.sortBy,
                                      underline: const SizedBox(),
                                      icon: const Icon(Icons.sort),
                                      items: const [
                                        DropdownMenuItem(value: 'price_asc', child: Text('Сначала дешевые')),
                                        DropdownMenuItem(value: 'price_desc', child: Text('Сначала дорогие')),
                                        DropdownMenuItem(value: 'date_desc', child: Text('Свежие предложения')),
                                      ],
                                      onChanged: (val) {
                                        if (val != null) appState.setSortBy(val);
                                      },
                                    ),
                                  ],
                                ),
                                
                                const SizedBox(height: 12),
                                
                                // Service list view
                                appState.isLoading
                                    ? const Center(
                                        child: Padding(
                                          padding: EdgeInsets.symmetric(vertical: 40.0),
                                          child: CircularProgressIndicator(),
                                        ),
                                      )
                                    : appState.errorMessage != null
                                        ? Center(
                                            child: Padding(
                                              padding: const EdgeInsets.symmetric(vertical: 40.0),
                                              child: Text(appState.errorMessage!),
                                            ),
                                          )
                                        : appState.searchResults.isEmpty
                                            ? Center(
                                                child: Padding(
                                                  padding: const EdgeInsets.symmetric(vertical: 40.0),
                                                  child: Column(
                                                    mainAxisAlignment: MainAxisAlignment.center,
                                                    children: [
                                                      Icon(
                                                        Icons.search_off,
                                                        size: 80,
                                                        color: theme.colorScheme.primary.withValues(alpha: 0.6),
                                                      ),
                                                      const SizedBox(height: 16),
                                                      Text(
                                                        "Услуги не найдены",
                                                        style: theme.textTheme.titleLarge?.copyWith(
                                                          fontWeight: FontWeight.bold,
                                                          color: const Color(0xFF212121),
                                                        ),
                                                      ),
                                                      const SizedBox(height: 8),
                                                      Text(
                                                        "К сожалению, в этом городе пока нет предложений по данной услуге. Мы постоянно расширяем базу клиник. Попробуйте выбрать другой город или категорию.",
                                                        textAlign: TextAlign.center,
                                                        style: theme.textTheme.bodyMedium?.copyWith(
                                                          color: Colors.grey[600],
                                                          height: 1.5,
                                                        ),
                                                      ),
                                                    ],
                                                  ),
                                                ),
                                              )
                                            : ListView.builder(
                                                shrinkWrap: true,
                                                physics: const NeverScrollableScrollPhysics(),
                                                itemCount: appState.searchResults.length,
                                                itemBuilder: (context, index) {
                                                  final item = appState.searchResults[index];
                                                  return _buildServiceCard(context, item, appState);
                                                },
                                              ),
                              ],
                            ),
                          ),
                        ],
                      ),
                      
                      const SizedBox(height: 48), // Spacer before footer
                      
                      // Footer at the absolute bottom of page scroll
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.symmetric(vertical: 16, horizontal: 24),
                        decoration: BoxDecoration(
                          color: Colors.grey[200]?.withValues(alpha: 0.5),
                          borderRadius: BorderRadius.circular(16),
                        ),
                        child: Center(
                          child: Text(
                            "© 2026 MedServicePrice.kz. Разработано Командой 65 для Хакатона Терриконовой Долины.",
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              fontSize: 12,
                              color: Colors.grey[500],
                              fontWeight: FontWeight.w500,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(height: 24),
                    ],
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
      floatingActionButton: AnimatedScale(
        scale: _showBackToTopButton ? 1.0 : 0.0,
        duration: const Duration(milliseconds: 300),
        child: FloatingActionButton(
          onPressed: _showBackToTopButton
              ? () {
                  _scrollController.animateTo(
                    0.0,
                    duration: const Duration(milliseconds: 500),
                    curve: Curves.easeInOut,
                  );
                }
              : null,
          backgroundColor: const Color(0xFF008080),
          foregroundColor: Colors.white,
          child: const Icon(Icons.arrow_upward),
        ),
      ),
    );
  }

  /// Reusable Filter Panel (Sidebar or Modal Sheet)
  Widget _buildFilterPanel(BuildContext context, AppState appState, {bool showCityFilter = true}) {
    final theme = Theme.of(context);

    return SingleChildScrollView(
      padding: const EdgeInsets.all(16.0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (showCityFilter) ...[
            // City Filter
            Text('Город', style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            DropdownButtonFormField<String>(
              decoration: const InputDecoration(border: OutlineInputBorder(), contentPadding: EdgeInsets.symmetric(horizontal: 12)),
              value: appState.selectedCity,
              items: appState.cities.map((city) => DropdownMenuItem(value: city, child: Text(city))).toList(),
              onChanged: (val) => appState.setCity(val),
            ),
            const SizedBox(height: 20),
          ],

          // Category Chips Filter
          Text('Категория', style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8.0,
            runSpacing: 4.0,
            children: appState.categories.map((cat) {
              final isSelected = appState.selectedCategory == cat;
              return FilterChip(
                label: Text(cat),
                selected: isSelected,
                onSelected: (selected) {
                  appState.setCategory(selected ? cat : null);
                },
              );
            }).toList(),
          ),

          const SizedBox(height: 20),

          // Price Slider Filter
          Text(
            'Цена (KZT)',
            style: theme.textTheme.titleSmall?.copyWith(fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 12),
          PriceRangeFilterWidget(appState: appState),
        ],
      ),
    );
  }

  /// Service Offer Card
  Widget _buildServiceCard(BuildContext context, Map<String, dynamic> item, AppState appState) {
    final theme = Theme.of(context);
    final clinic = item['clinic'] as Map<String, dynamic>? ?? {};
    final String serviceId = item['id'] ?? '';
    final String rawName = item['raw_name'] ?? '';
    final String normName = item['norm_name'] ?? '';
    final double price = double.tryParse(item['price_kzt']?.toString() ?? '0') ?? 0.0;
    final String clinicName = clinic['name'] ?? 'Неизвестная клиника';
    final String address = clinic['address'] ?? '';
    final String parsedAtStr = item['parsed_at'] ?? '';
    
    DateTime? parsedDate;
    if (parsedAtStr.isNotEmpty) {
      try {
        parsedDate = DateTime.parse(parsedAtStr);
      } catch (_) {}
    }

    final dateFormatted = parsedDate != null 
        ? DateFormat('dd.MM.yyyy HH:mm').format(parsedDate) 
        : parsedAtStr;

    final inCompare = appState.isInComparison(serviceId);

    // Вычисляем, является ли цена минимальной для этой конкретной услуги среди результатов поиска
    final String targetName = normName.isNotEmpty ? normName : rawName;
    double minPriceForThisService = double.infinity;
    for (final otherItem in appState.searchResults) {
      final String oName = otherItem['norm_name'] ?? otherItem['raw_name'] ?? '';
      if (oName == targetName) {
        final double oPrice = double.tryParse(otherItem['price_kzt']?.toString() ?? '0') ?? 0.0;
        if (oPrice > 0 && oPrice < minPriceForThisService) {
          minPriceForThisService = oPrice;
        }
      }
    }
    final bool isBestPrice = price <= minPriceForThisService && price > 0;

    return HoverableServiceCard(
      builder: (context, isHovered) {
        return Card(
          margin: const EdgeInsets.symmetric(vertical: 8.0),
          elevation: isHovered ? 8 : 2,
          shadowColor: Colors.black.withValues(alpha: isHovered ? 0.25 : 0.1),
          color: Colors.white,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          child: InkWell(
            borderRadius: BorderRadius.circular(16),
            onTap: () {
              // Open Clinic Detail Card
              final String clinicId = clinic['id'] ?? '';
              if (clinicId.isNotEmpty) {
                Navigator.push(
                  context,
                  MaterialPageRoute(builder: (_) => ClinicDetailScreen(clinicId: clinicId)),
                );
              }
            },
            child: Padding(
              padding: const EdgeInsets.all(16.0),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // Header: Name & Price
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              normName.isNotEmpty ? normName : rawName,
                              style: theme.textTheme.titleMedium?.copyWith(
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                            if (normName.isNotEmpty && rawName != normName)
                              Text(
                                'Оригинал: $rawName',
                                style: theme.textTheme.bodySmall?.copyWith(color: Colors.grey),
                              ),
                          ],
                        ),
                      ),
                      // Bookmark / Save Button
                      Consumer<AppState>(
                        builder: (ctx, state, _) {
                          final bool saved = state.isSaved(serviceId);
                          return IconButton(
                            icon: Icon(
                              saved ? Icons.bookmark : Icons.bookmark_border,
                              color: saved ? const Color(0xFF008080) : Colors.grey,
                              size: 20,
                            ),
                            tooltip: saved ? 'Убрать из сохранённых' : 'Сохранить',
                            padding: EdgeInsets.zero,
                            constraints: const BoxConstraints(),
                            onPressed: () => state.toggleSave(item),
                          );
                        },
                      ),
                      const SizedBox(width: 8),
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          if (isBestPrice) ...[
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                              decoration: BoxDecoration(
                                color: Colors.green.withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(8),
                              ),
                              child: const Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Icon(Icons.check_circle_outline, color: Colors.green, size: 12),
                                  SizedBox(width: 4),
                                  Text(
                                    "Выгодно",
                                    style: TextStyle(
                                      color: Colors.green,
                                      fontSize: 10,
                                      fontWeight: FontWeight.bold,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            const SizedBox(height: 4),
                          ],
                          Text(
                            '${price.toInt()} ₸',
                            style: theme.textTheme.headlineSmall?.copyWith(
                              color: theme.colorScheme.primary,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                  
                  const SizedBox(height: 12),
                  
                  // Clinic Details
                  Row(
                    children: [
                      const Icon(Icons.local_hospital, size: 16, color: Colors.blueAccent),
                      const SizedBox(width: 6),
                      Text(
                        clinicName,
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                    ],
                  ),
                  
                  if (address.isNotEmpty && address != 'Не указан') ...[
                    const SizedBox(height: 4),
                    Row(
                      children: [
                        const Icon(Icons.location_on, size: 16, color: Colors.grey),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            address,
                            style: theme.textTheme.bodyMedium?.copyWith(color: Colors.grey[700]),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                      ],
                    ),
                  ],
                  
                  const Divider(height: 24),
                  
                  // Actions
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Text(
                        'Обновлено: $dateFormatted',
                        style: theme.textTheme.bodySmall?.copyWith(color: Colors.grey),
                      ),
                      Row(
                        children: [
                          // View Price History Graph
                          IconButton(
                            icon: const Icon(Icons.show_chart, color: Colors.green),
                            tooltip: 'История цены',
                            onPressed: () {
                              Navigator.push(
                                context,
                                MaterialPageRoute(
                                  builder: (_) => HistoryScreen(serviceId: serviceId),
                                ),
                              );
                            },
                          ),
                          const SizedBox(width: 8),
                          // Add to Comparison
                          ElevatedButton.icon(
                            style: ElevatedButton.styleFrom(
                              backgroundColor: inCompare ? Colors.amber[800] : null,
                              foregroundColor: inCompare ? Colors.white : null,
                            ),
                            onPressed: () => appState.toggleComparison(item),
                            icon: Icon(inCompare ? Icons.check : Icons.add),
                            label: Text(inCompare ? 'В сравнении' : 'Сравнить'),
                          ),
                        ],
                      )
                    ],
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

class HoverableServiceCard extends StatefulWidget {
  final Widget Function(BuildContext context, bool isHovered) builder;
  const HoverableServiceCard({super.key, required this.builder});

  @override
  State<HoverableServiceCard> createState() => _HoverableServiceCardState();
}

class _HoverableServiceCardState extends State<HoverableServiceCard> {
  bool _isHovered = false;

  @override
  Widget build(BuildContext context) {
    return MouseRegion(
      onEnter: (_) => setState(() => _isHovered = true),
      onExit: (_) => setState(() => _isHovered = false),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 200),
        curve: Curves.easeOut,
        transform: _isHovered
            ? Matrix4.translationValues(0.0, -4.0, 0.0)
            : Matrix4.identity(),
        child: widget.builder(context, _isHovered),
      ),
    );
  }
}

class PriceRangeFilterWidget extends StatefulWidget {
  final AppState appState;
  const PriceRangeFilterWidget({super.key, required this.appState});

  @override
  State<PriceRangeFilterWidget> createState() => _PriceRangeFilterWidgetState();
}

class _PriceRangeFilterWidgetState extends State<PriceRangeFilterWidget> {
  late TextEditingController _minController;
  late TextEditingController _maxController;

  @override
  void initState() {
    super.initState();
    _minController = TextEditingController(text: widget.appState.minPrice.toInt().toString());
    _maxController = TextEditingController(text: widget.appState.maxPrice.toInt().toString());
  }

  @override
  void didUpdateWidget(covariant PriceRangeFilterWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    final minText = widget.appState.minPrice.toInt().toString();
    final maxText = widget.appState.maxPrice.toInt().toString();
    if (_minController.text != minText && !_minController.selection.isValid) {
      _minController.text = minText;
    } else if (_minController.text != minText && _minController.text.isEmpty) {
      _minController.text = minText;
    }
    if (_maxController.text != maxText && !_maxController.selection.isValid) {
      _maxController.text = maxText;
    } else if (_maxController.text != maxText && _maxController.text.isEmpty) {
      _maxController.text = maxText;
    }
  }

  @override
  void dispose() {
    _minController.dispose();
    _maxController.dispose();
    super.dispose();
  }

  void _updateMinPrice(String val) {
    final double? minVal = double.tryParse(val);
    if (minVal != null) {
      final double clampedMin = minVal.clamp(0.0, widget.appState.maxPrice);
      widget.appState.setPriceRange(clampedMin, widget.appState.maxPrice);
      widget.appState.applyPriceFilter();
    }
  }

  void _updateMaxPrice(String val) {
    final double? maxVal = double.tryParse(val);
    if (maxVal != null) {
      final double clampedMax = maxVal.clamp(widget.appState.minPrice, 100000.0);
      widget.appState.setPriceRange(widget.appState.minPrice, clampedMax);
      widget.appState.applyPriceFilter();
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: TextFormField(
                controller: _minController,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'От (KZT)',
                  border: OutlineInputBorder(),
                  contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                ),
                onFieldSubmitted: _updateMinPrice,
                onEditingComplete: () {
                  _updateMinPrice(_minController.text);
                  FocusScope.of(context).unfocus();
                },
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: TextFormField(
                controller: _maxController,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'До (KZT)',
                  border: OutlineInputBorder(),
                  contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                ),
                onFieldSubmitted: _updateMaxPrice,
                onEditingComplete: () {
                  _updateMaxPrice(_maxController.text);
                  FocusScope.of(context).unfocus();
                },
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        RangeSlider(
          values: RangeValues(widget.appState.minPrice, widget.appState.maxPrice),
          min: 0,
          max: 100000,
          divisions: 20,
          activeColor: const Color(0xFF008080),
          inactiveColor: const Color(0xFF008080).withValues(alpha: 0.2),
          labels: RangeLabels(
            '${widget.appState.minPrice.toInt()} KZT',
            '${widget.appState.maxPrice.toInt()} KZT',
          ),
          onChanged: (values) {
            widget.appState.setPriceRange(values.start, values.end);
            setState(() {
              _minController.text = values.start.toInt().toString();
              _maxController.text = values.end.toInt().toString();
            });
          },
          onChangeEnd: (values) {
            widget.appState.applyPriceFilter();
          },
        ),
      ],
    );
  }
}
