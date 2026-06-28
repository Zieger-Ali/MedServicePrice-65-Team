import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'providers/app_state.dart';
import 'screens/search_screen.dart';
import 'screens/login_screen.dart';
import 'screens/register_screen.dart';
import 'screens/profile_screen.dart';

void main() {
  runApp(
    MultiProvider(
      providers: [
        ChangeNotifierProvider(create: (_) => AppState()),
      ],
      child: const MedServicePriceApp(),
    ),
  );
}

class MedServicePriceApp extends StatelessWidget {
  const MedServicePriceApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'MedServicePrice.kz',
      debugShowCheckedModeBanner: false,
      themeMode: ThemeMode.light,

      // Postcard Light Theme
      theme: ThemeData(
        useMaterial3: true,
        scaffoldBackgroundColor: const Color(0xFFF5F5F5),
        colorScheme: ColorScheme.fromSeed(
          seedColor: const Color(0xFF008080),
          primary: const Color(0xFF008080),
          secondary: const Color(0xFF009688),
          onSurface: const Color(0xFF212121),
          brightness: Brightness.light,
        ),
        textTheme: const TextTheme(
          bodyLarge: TextStyle(color: Color(0xFF212121)),
          bodyMedium: TextStyle(color: Color(0xFF212121)),
          titleMedium: TextStyle(color: Color(0xFF212121)),
        ),
        sliderTheme: const SliderThemeData(
          activeTrackColor: Color(0xFF008080),
          inactiveTrackColor: Color(0xFFB2DFDB),
          thumbColor: Color(0xFF008080),
        ),
        appBarTheme: const AppBarTheme(
          centerTitle: true,
          elevation: 0,
          backgroundColor: Colors.transparent,
          foregroundColor: Color(0xFF212121),
        ),
        chipTheme: const ChipThemeData(
          pressElevation: 1,
        ),
      ),

      home: const SearchScreen(),
      routes: {
        '/login': (_) => const LoginScreen(),
        '/register': (_) => const RegisterScreen(),
        '/profile': (_) => const ProfileScreen(),
      },
    );
  }
}

