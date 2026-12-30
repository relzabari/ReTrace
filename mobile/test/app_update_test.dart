import 'package:exercise_tracker_prototype/features/about/app_update.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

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
    expect(newerRelease('0.2.9', release), 'v0.2.10');
    expect(newerRelease('0.2.10', release), isNull);
    expect(newerRelease('0.3.0', release), isNull);
    for (final change in [
      {'draft': true},
      {'prerelease': true},
      {'assets': []},
      {'tag_name': 'invalid'},
    ]) {
      expect(newerRelease('0.2.9', {...release, ...change}), isNull);
    }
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
