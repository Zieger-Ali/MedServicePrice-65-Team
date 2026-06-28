import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:med_service_price/providers/app_state.dart';
import 'package:med_service_price/main.dart';

void main() {
  testWidgets('MedServicePriceApp title smoke test', (WidgetTester tester) async {
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider(create: (_) => AppState()),
        ],
        child: const MedServicePriceApp(),
      ),
    );

    // Verify that the app title is displayed on screen
    expect(find.text('MedServicePrice.kz'), findsAtLeast(1));
  });
}
