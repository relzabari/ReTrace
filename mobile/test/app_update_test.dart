import 'dart:async';

import 'package:exercise_tracker_prototype/features/about/about_page.dart';
import 'package:exercise_tracker_prototype/features/about/app_update.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';

void main() {
  const release = {
    'tag_name': 'v0.2.10',
    'draft': false,
    'prerelease': false,
    'assets': [
      {'name': 'ReTrace.apk', 'state': 'uploaded'},
    ],
  };

  test('only a newer stable Android release is offered', () {
    expect(compareRelease('0.2.9', release)?.newerTag, 'v0.2.10');
    expect(compareRelease('0.2.10', release), (newerTag: null));
    expect(compareRelease('0.3.0', release), (newerTag: null));
    for (final change in [
      {'draft': true},
      {'prerelease': true},
      {'assets': []},
      {'tag_name': 'invalid'},
    ]) {
      expect(compareRelease('0.2.9', {...release, ...change}), isNull);
    }
  });

  testWidgets('About checks on demand, handles failure and offers a retry', (
    tester,
  ) async {
    final pending = Completer<UpdateResult?>();
    final checks = [
      pending.future,
      Future<UpdateResult?>.value((newerTag: null)),
      Future<UpdateResult?>.value((newerTag: 'v0.2.10')),
    ];
    await tester.pumpWidget(
      MaterialApp(
        home: AboutPage(
          loadPackageInfo: () async => PackageInfo(
            appName: 'ReTrace',
            packageName: 'retrace',
            version: '0.2.4',
            buildNumber: '9',
          ),
          checkUpdate: () => checks.removeAt(0),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final button = find.text('בדוק עדכונים');
    await tester.tap(button);
    await tester.pump();
    expect(find.text('בודק עדכונים…'), findsOneWidget);
    await tester.tap(find.text('בודק עדכונים…'));
    expect(checks, hasLength(2));
    pending.complete(null);
    await tester.pumpAndSettle();
    expect(find.textContaining('לא ניתן לבדוק'), findsOneWidget);
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(find.text('האפליקציה מעודכנת.'), findsOneWidget);
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(find.text('הורדת העדכון'), findsOneWidget);
    await tester.tap(find.text('לא עכשיו'));
    await tester.pumpAndSettle();
    expect(button, findsOneWidget);
  });

  testWidgets('download requires confirmation and targets the offered tag', (
    tester,
  ) async {
    final calls = <MethodCall>[];
    const channel = MethodChannel('retrace/updates');
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      calls.add(call);
      return null;
    });
    await tester.pumpWidget(const MaterialApp(home: Scaffold()));
    final context = tester.element(find.byType(Scaffold));
    for (final action in ['לא עכשיו', 'הורדת העדכון']) {
      final result = offerUpdate(context, 'v0.2.10');
      await tester.pumpAndSettle();
      expect(calls, isEmpty);
      await tester.tap(find.text(action));
      await tester.pumpAndSettle();
      expect(await result, action == 'הורדת העדכון');
    }
    expect(calls.single.method, 'download');
    expect(calls.single.arguments, 'v0.2.10');
  });
}
