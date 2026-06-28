import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../providers/app_state.dart';

class ProfileScreen extends StatefulWidget {
  const ProfileScreen({super.key});
  @override
  State<ProfileScreen> createState() => _ProfileScreenState();
}

class _ProfileScreenState extends State<ProfileScreen> {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      context.read<AppState>().refreshProfile();
    });
  }

  void _confirmLogout(BuildContext ctx) {
    showDialog(
      context: ctx,
      builder: (dlg) => AlertDialog(
        title: const Text('Выход из аккаунта'),
        content: const Text('Вы уверены, что хотите выйти?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dlg), child: const Text('Отмена')),
          TextButton(
            onPressed: () {
              Navigator.pop(dlg);
              context.read<AppState>().logout();
              Navigator.pop(ctx);
            },
            child: const Text('Выйти', style: TextStyle(color: Colors.red)),
          ),
        ],
      ),
    );
  }

  void _showHistoryBottomSheet(BuildContext context, String title, List<String> history) {
    showModalBottomSheet(
      context: context,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return Container(
          padding: const EdgeInsets.symmetric(vertical: 20, horizontal: 16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                title,
                style: Theme.of(context).textTheme.titleLarge?.copyWith(fontWeight: FontWeight.bold),
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 16),
              if (history.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 32),
                  child: Text(
                    'История пока пуста',
                    style: TextStyle(color: Colors.grey[500], fontSize: 16),
                    textAlign: TextAlign.center,
                  ),
                )
              else
                Flexible(
                  child: ListView.builder(
                    shrinkWrap: true,
                    itemCount: history.length,
                    itemBuilder: (context, index) {
                      return ListTile(
                        leading: const Icon(Icons.history, color: Color(0xFF008080)),
                        title: Text(history[index]),
                      );
                    },
                  ),
                ),
            ],
          ),
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final appState = context.watch<AppState>();
    final theme = Theme.of(context);

    final String userName = appState.userName;
    final String userEmail = appState.userEmail;
    final String initials = appState.userInitials;
    final int savedCount = appState.savedCount;
    final List<Map<String, dynamic>> savedServices = appState.savedServices.toList();

    return Scaffold(
      backgroundColor: const Color(0xFFF5F5F5),
      appBar: AppBar(
        title: Row(mainAxisSize: MainAxisSize.min, children: [
          const Icon(Icons.health_and_safety, color: Color(0xFF008080), size: 24),
          const SizedBox(width: 8),
          Text('MedServicePrice.kz',
            style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold)),
        ]),
        actions: [
          IconButton(
            icon: const Icon(Icons.settings_outlined),
            tooltip: 'Настройки',
            onPressed: () => ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: Text('Настройки в разработке'))),
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            // ── 1. PROFILE CARD ──────────────────────────────────
            Card(
              elevation: 3,
              shadowColor: Colors.black12,
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
              clipBehavior: Clip.antiAlias,
              child: Container(
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    colors: [Color(0xFF008080), Color(0xFF004D40)],
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                  ),
                ),
                padding: const EdgeInsets.all(24),
                child: Row(
                  children: [
                    Container(
                      width: 72,
                      height: 72,
                      decoration: BoxDecoration(
                        shape: BoxShape.circle,
                        color: Colors.white24,
                        border: Border.all(color: Colors.white, width: 2),
                      ),
                      child: Center(
                        child: Text(initials,
                          style: const TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.bold)),
                      ),
                    ),
                    const SizedBox(width: 16),
                    Expanded(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text(userName,
                          style: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold),
                          maxLines: 1, overflow: TextOverflow.ellipsis),
                        const SizedBox(height: 4),
                        Text(userEmail,
                          style: const TextStyle(color: Colors.white70, fontSize: 13),
                          maxLines: 1, overflow: TextOverflow.ellipsis),
                      ]),
                    ),
                    IconButton(
                      icon: const Icon(Icons.logout, color: Colors.white70),
                      tooltip: 'Выйти',
                      onPressed: () => _confirmLogout(context),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 16),

            // ── 2. STATS CARD ────────────────────────────────────
            Card(
              elevation: 2,
              shadowColor: Colors.black12,
              color: Colors.white,
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
              child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 20, horizontal: 16),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                  children: [
                    _StatColumn(
                      value: savedCount,
                      label: 'Сохранено',
                      icon: Icons.bookmark_outlined,
                    ),
                    Container(width: 1, height: 48, color: Colors.grey[200]),
                    _StatColumn(
                      label: 'История поисков',
                      icon: Icons.search,
                      onTap: () => _showHistoryBottomSheet(context, 'История поисков', appState.searchHistory),
                    ),
                    Container(width: 1, height: 48, color: Colors.grey[200]),
                    _StatColumn(
                      label: 'История сравнений',
                      icon: Icons.compare_arrows,
                      onTap: () => _showHistoryBottomSheet(context, 'История сравнений', appState.compareHistory),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 24),

            // ── 3. SAVED SERVICES ────────────────────────────────
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text('Сохранённые услуги',
                  style: theme.textTheme.titleMedium?.copyWith(fontWeight: FontWeight.bold)),
                if (savedServices.isNotEmpty)
                  TextButton(
                    onPressed: () {},
                    child: const Text('См. все', style: TextStyle(color: Color(0xFF008080))),
                  ),
              ],
            ),
            const SizedBox(height: 8),

            if (savedServices.isEmpty)
              Card(
                color: Colors.white,
                elevation: 1,
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 40, horizontal: 24),
                  child: Column(children: [
                    Icon(Icons.bookmark_border, size: 56, color: Colors.grey[400]),
                    const SizedBox(height: 12),
                    Text('У вас пока нет сохранённых услуг',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.grey[600], fontSize: 15)),
                    const SizedBox(height: 8),
                    Text('Нажмите на иконку закладки на карточке услуги, чтобы сохранить её',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.grey[400], fontSize: 13)),
                  ]),
                ),
              )
            else
              ListView.builder(
                shrinkWrap: true,
                physics: const NeverScrollableScrollPhysics(),
                itemCount: savedServices.length,
                itemBuilder: (ctx, idx) => _SavedServiceCard(
                  item: savedServices[idx],
                  appState: appState,
                ),
              ),

            const SizedBox(height: 32),
            Text('© 2026 MedServicePrice.kz. Команда 65',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.grey[400], fontSize: 12)),
            const SizedBox(height: 16),
          ],
        ),
      ),
    );
  }
}

class _StatColumn extends StatelessWidget {
  final int? value;
  final String label;
  final IconData icon;
  final VoidCallback? onTap;

  const _StatColumn({
    this.value,
    required this.label,
    required this.icon,
    this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final content = Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, color: const Color(0xFF008080), size: 28),
        if (value != null) ...[
          const SizedBox(height: 6),
          Text(
            '$value',
            style: const TextStyle(fontSize: 24, fontWeight: FontWeight.bold, color: Color(0xFF008080)),
          ),
        ],
        const SizedBox(height: 6),
        Text(
          label,
          style: TextStyle(fontSize: 12, color: Colors.grey[600], fontWeight: FontWeight.w600),
          textAlign: TextAlign.center,
        ),
      ],
    );

    if (onTap != null) {
      return InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          child: content,
        ),
      );
    }
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      child: content,
    );
  }
}

class _SavedServiceCard extends StatelessWidget {
  final Map<String, dynamic> item;
  final AppState appState;
  const _SavedServiceCard({required this.item, required this.appState});

  @override
  Widget build(BuildContext context) {
    final String serviceId = item['id'] as String? ?? '';
    final String rawName = item['raw_name'] as String? ?? '';
    final String normName = item['norm_name'] as String? ?? '';
    final double price = double.tryParse(item['price_kzt']?.toString() ?? '0') ?? 0;
    final clinic = item['clinic'] as Map<String, dynamic>? ?? {};
    final String clinicName = clinic['name'] as String? ?? 'Неизвестная клиника';
    final String address = clinic['address'] as String? ?? '';
    final bool inCompare = appState.isInComparison(serviceId);

    return Card(
      margin: const EdgeInsets.symmetric(vertical: 6),
      elevation: 2,
      shadowColor: Colors.black12,
      color: Colors.white,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(
              child: Text(normName.isNotEmpty ? normName : rawName,
                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15)),
            ),
            IconButton(
              icon: const Icon(Icons.bookmark, color: Color(0xFF008080), size: 20),
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(),
              tooltip: 'Убрать из сохранённых',
              onPressed: () => appState.toggleSave(item),
            ),
          ]),
          const SizedBox(height: 4),
          Text(clinicName,
            style: const TextStyle(color: Color(0xFF008080), fontWeight: FontWeight.w600, fontSize: 13)),
          if (address.isNotEmpty && address != 'Не указан') ...[
            const SizedBox(height: 4),
            Row(children: [
              const Icon(Icons.location_on_outlined, size: 14, color: Colors.grey),
              const SizedBox(width: 4),
              Expanded(child: Text(address,
                style: const TextStyle(color: Colors.grey, fontSize: 12),
                maxLines: 1, overflow: TextOverflow.ellipsis)),
            ]),
          ],
          const Divider(height: 20),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text('${price.toInt()} ₸',
                style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold, color: Color(0xFF008080))),
              ElevatedButton.icon(
                style: ElevatedButton.styleFrom(
                  backgroundColor: inCompare ? const Color(0xFFE65100) : null,
                  foregroundColor: inCompare ? Colors.white : null,
                  padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                ),
                onPressed: () => appState.toggleComparison(item),
                icon: Icon(inCompare ? Icons.check : Icons.add, size: 16),
                label: Text(inCompare ? 'В сравнении' : 'Сравнить',
                  style: const TextStyle(fontSize: 13)),
              ),
            ],
          ),
        ]),
      ),
    );
  }
}
