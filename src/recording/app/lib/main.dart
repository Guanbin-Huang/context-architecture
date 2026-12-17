// alldayrec client. Native code keeps the microphone open (or follows the BLE recorder), cuts the stream into pieces
// whose length follows the app state and uploads them in order: on Android RecorderService.kt + Ble.kt (Opus/Ogg,
// START_STICKY, survives a kill), on iOS Recorder.swift + Ble.swift (Opus/Ogg, `audio` and `bluetooth-central`
// background modes). This side is settings, status and the pages in a WebView.
import 'package:flutter/material.dart';

import 'consent.dart';
import 'debug_server.dart';
import 'home.dart';
import 'l10n/app_localizations.dart';
import 'recorder.dart';

/// The app's language from the system's: Chinese for any zh (zh-Hans, zh-Hant, zh-HK...), English for everything else.
Locale appLocale(Locale? system) => system?.languageCode == 'zh' ? const Locale('zh') : const Locale('en');

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  debugReset();  // the debug interface is off in a new engine: the native side too
  // errors nothing caught go into the device log too; Flutter reports them as before
  FlutterError.onError = (d) {
    FlutterError.presentError(d);
    Recorder.error(d.exception, d.stack);
  };
  WidgetsBinding.instance.platformDispatcher.onError = (e, s) {
    Recorder.error(e, s);
    return false;  // not handled here: the engine reports it as before
  };
  runApp(MaterialApp(
    home: const Consent(child: Home()),
    builder: (_, child) => DebugBanner(child: child!),  // while the debug interface is on: that it is, on every page
    localizationsDelegates: AppLocalizations.localizationsDelegates,
    supportedLocales: AppLocalizations.supportedLocales,
    localeResolutionCallback: (system, _) => appLocale(system),
    debugShowCheckedModeBanner: false,
    theme: jarvisTheme(Brightness.light),
    darkTheme: jarvisTheme(Brightness.dark),
    themeMode: ThemeMode.system,
  ));
}

ThemeData jarvisTheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final paper = dark ? Colors.black : const Color(0xfffaf9f6);
  final ink = dark ? const Color(0xfff5f5f7) : const Color(0xff19191b);
  final muted = dark ? const Color(0xff98989f) : const Color(0xff737377);
  final line = dark ? const Color(0xff262628) : const Color(0xffe5e4e0);
  const selected = Color(0xffc45c50);
  final colors = ColorScheme.fromSeed(seedColor: ink, brightness: brightness,
      dynamicSchemeVariant: DynamicSchemeVariant.monochrome).copyWith(
    surface: paper, onSurface: ink, onSurfaceVariant: muted, primary: ink, onPrimary: paper,
    outlineVariant: line, surfaceTint: Colors.transparent,
  );
  return ThemeData(
    useMaterial3: true, colorScheme: colors, scaffoldBackgroundColor: paper,
    dividerTheme: DividerThemeData(color: line, thickness: 0.5),
    appBarTheme: AppBarThemeData(
      backgroundColor: paper, foregroundColor: ink, elevation: 0, scrolledUnderElevation: 0,
      centerTitle: false, titleSpacing: 19, toolbarHeight: 50,
      titleTextStyle: TextStyle(fontSize: 21, fontWeight: FontWeight.w600, color: ink, letterSpacing: -0.4),
    ),
    navigationBarTheme: NavigationBarThemeData(
      height: 58, elevation: 0, backgroundColor: paper, indicatorColor: Colors.transparent,
      iconTheme: WidgetStateProperty.resolveWith((s) =>
          IconThemeData(size: 23, color: s.contains(WidgetState.selected) ? selected : muted)),
      labelTextStyle: WidgetStateProperty.resolveWith((s) => TextStyle(
          fontSize: 11, fontWeight: FontWeight.w500,
          color: s.contains(WidgetState.selected) ? selected : muted)),
    ),
    listTileTheme: ListTileThemeData(iconColor: ink, textColor: ink, minLeadingWidth: 24, horizontalTitleGap: 14),
  );
}
