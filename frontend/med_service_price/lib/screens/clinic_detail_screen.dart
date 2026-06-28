import "package:flutter/material.dart";
import "package:flutter_map/flutter_map.dart";
import "package:latlong2/latlong.dart";
import "package:url_launcher/url_launcher.dart";
import "../services/api_service.dart";

class ClinicDetailScreen extends StatefulWidget {
  final String clinicId;
  const ClinicDetailScreen({super.key, required this.clinicId});

  @override
  State<ClinicDetailScreen> createState() => _ClinicDetailScreenState();
}

class _ClinicDetailScreenState extends State<ClinicDetailScreen> {
  final ApiService _apiService = ApiService();

  bool _isLoading = true;
  String? _error;
  Map<String, dynamic>? _clinicData;
  late LatLng _coords;

  @override
  void initState() {
    super.initState();
    _coords = const LatLng(43.238940, 76.889709); // Almaty default
    _fetchDetails();
  }

  Future<void> _fetchDetails() async {
    try {
      final data = await _apiService.getClinicDetails(widget.clinicId);

      // Use exact coordinates from database (populated by parsers)
      LatLng coords;
      final lat = data["latitude"];
      final lon = data["longitude"];
      if (lat != null && lon != null) {
        coords = LatLng(
          double.parse(lat.toString()),
          double.parse(lon.toString()),
        );
      } else {
        // Fallback to city center — no Nominatim calls
        coords = _getCityCenterCoords(data["city"] ?? "");
      }

      setState(() {
        _clinicData = data;
        _coords = coords;
        _isLoading = false;
      });
    } catch (e) {
      setState(() {
        _error = "Не удалось загрузить данные клиники";
        _isLoading = false;
      });
    }
  }

  /// City center coordinates (fallback when DB has no coords).
  LatLng _getCityCenterCoords(String city) {
    final c = city.toLowerCase();
    if (c.contains("astana") || c.contains("астана")) {
      return const LatLng(51.169392, 71.449074);
    } else if (c.contains("shymkent") || c.contains("шымкент")) {
      return const LatLng(42.341700, 69.590100);
    } else if (c.contains("karaganda") || c.contains("караганда")) {
      return const LatLng(49.801900, 73.090600);
    } else if (c.contains("aktobe") || c.contains("актобе")) {
      return const LatLng(50.283900, 57.166900);
    }
    return const LatLng(43.238940, 76.889709); // Almaty
  }

  /// Opens 2GIS with an address search query for reliable clinic navigation.
  Future<void> _open2GIS(String address, String city) async {
    // Используем поиск по адресу — самый надёжный способ открыть
    // конкретное здание в 2GIS. Координатный deeplink даёт точку на карте
    // без привязки к зданию/компании.
    final String query = (city.isNotEmpty && address.isNotEmpty && address != "Не указан")
        ? "$city, $address"
        : city.isNotEmpty
            ? city
            : address;

    final Uri targetUri = Uri.parse(
      "https://2gis.kz/search/${Uri.encodeComponent(query)}",
    );

    try {
      if (await canLaunchUrl(targetUri)) {
        await launchUrl(targetUri, mode: LaunchMode.externalApplication);
      } else {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text("Не удалось открыть 2GIS")),
          );
        }
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text("Не удалось открыть 2GIS")),
        );
      }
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

    if (_error != null || _clinicData == null) {
      return Scaffold(
        appBar: AppBar(title: const Text("Ошибка")),
        body: Center(child: Text(_error ?? "Неизвестная ошибка")),
      );
    }

    final String name = _clinicData!["name"] ?? "";
    final String city = _clinicData!["city"] ?? "";
    final String address = _clinicData!["address"] ?? "";
    final String phone = _clinicData!["phone"] ?? "";
    final String workingHours = _clinicData!["working_hours"] ?? "";
    final List services = _clinicData!["services"] ?? [];

    return Scaffold(
      appBar: AppBar(
        title: Text(name),
        elevation: 0,
      ),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 1000),
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                // ── 1. MAP (OpenStreetMap tiles, exact GPS from DB) ───────
                SizedBox(
                  height: 240,
                  child: Stack(
                    children: [
                      FlutterMap(
                        options: MapOptions(
                          initialCenter: _coords,
                          initialZoom: 15.0,
                        ),
                        children: [
                          TileLayer(
                            urlTemplate:
                                "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                            userAgentPackageName: "kz.medserviceprice.app",
                          ),
                          MarkerLayer(
                            markers: [
                              Marker(
                                point: _coords,
                                width: 44,
                                height: 44,
                                child: Container(
                                  decoration: BoxDecoration(
                                    color: theme.colorScheme.primary,
                                    shape: BoxShape.circle,
                                    boxShadow: [
                                      BoxShadow(
                                        color: theme.colorScheme.primary
                                            .withValues(alpha: 0.4),
                                        blurRadius: 8,
                                        spreadRadius: 2,
                                      )
                                    ],
                                  ),
                                  child: const Icon(
                                    Icons.local_hospital,
                                    color: Colors.white,
                                    size: 24,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                      // Floating routing button
                      Positioned(
                        right: 16,
                        bottom: 16,
                        child: FloatingActionButton.extended(
                          heroTag: "route_2gis",
                          backgroundColor: const Color(0xFF008080),
                          foregroundColor: Colors.white,
                          onPressed: () => _open2GIS(address, city),
                          icon: const Icon(Icons.navigation),
                          label: const Text("В 2GIS"),
                        ),
                      ),
                    ],
                  ),
                ),

                Padding(
                  padding: const EdgeInsets.all(16.0),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      // ── 2. CLINIC CARD ───────────────────────────────────────
                      Card(
                        elevation: 3,
                        shadowColor: Colors.black.withValues(alpha: 0.1),
                        color: Colors.white,
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(16)),
                        child: Padding(
                          padding: const EdgeInsets.all(16.0),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                name,
                                style: theme.textTheme.titleLarge?.copyWith(
                                  fontWeight: FontWeight.bold,
                                  color: const Color(0xFF212121),
                                ),
                              ),
                              const SizedBox(height: 8),
                              const Divider(),
                              const SizedBox(height: 8),
                              _infoRow(
                                  Icons.location_on_outlined, "Адрес", address),
                              const SizedBox(height: 12),
                              _infoRow(Icons.phone_outlined, "Телефон", phone),
                              const SizedBox(height: 12),
                              _infoRow(Icons.access_time, "Режим работы",
                                  workingHours),
                            ],
                          ),
                        ),
                      ),

                      const SizedBox(height: 24),

                      // ── 3. CLINIC OFFERS LIST ────────────────────────────────
                      Text(
                        "Услуги и цены",
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                      const SizedBox(height: 12),

                      if (services.isEmpty)
                        const Padding(
                          padding: EdgeInsets.symmetric(vertical: 20),
                          child:
                              Center(child: Text("Нет активных услуг клиники.")),
                        )
                      else
                        ListView.builder(
                          shrinkWrap: true,
                          physics: const NeverScrollableScrollPhysics(),
                          itemCount: services.length,
                          itemBuilder: (ctx, i) {
                            final s = services[i];
                            final sName =
                                s["norm_name"] ?? s["raw_name"] ?? "";
                            final sPrice =
                                double.tryParse(
                                        s["price_kzt"]?.toString() ?? "0") ??
                                    0.0;
                            return Card(
                              margin: const EdgeInsets.symmetric(vertical: 6),
                              elevation: 2,
                              shadowColor: Colors.black.withValues(alpha: 0.1),
                              color: Colors.white,
                              shape: RoundedRectangleBorder(
                                  borderRadius: BorderRadius.circular(16)),
                              child: ListTile(
                                title: Text(sName,
                                    style: const TextStyle(
                                        fontWeight: FontWeight.w600)),
                                subtitle: Text(s["category"] ?? ""),
                                trailing: Text(
                                  "${sPrice.toInt()} ₸",
                                  style:
                                      theme.textTheme.titleMedium?.copyWith(
                                    color: theme.colorScheme.primary,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                              ),
                            );
                          },
                        ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _infoRow(IconData icon, String label, String value) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, size: 20, color: Colors.blueGrey),
        const SizedBox(width: 10),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(label,
                  style:
                      const TextStyle(fontSize: 12, color: Colors.grey)),
              const SizedBox(height: 2),
              Text(value,
                  style: const TextStyle(fontWeight: FontWeight.w500)),
            ],
          ),
        ),
      ],
    );
  }
}
