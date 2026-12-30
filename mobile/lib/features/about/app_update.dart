import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:package_info_plus/package_info_plus.dart';

List<int>? _parts(String version) {
  if (!RegExp(r'^v?[0-9]+\.[0-9]+\.[0-9]+$').hasMatch(version)) return null;
  return version.replaceFirst('v', '').split('.').map(int.parse).toList();
}

// A failed check is distinct from a successful check with no newer APK.
typedef UpdateResult = ({String? newerTag});

UpdateResult? compareRelease(String installed, Map<String, dynamic> release) {
  final tag = release['tag_name'];
  final assets = release['assets'];
  if (tag is! String ||
      release['draft'] != false ||
      release['prerelease'] != false ||
      assets is! List ||
      !assets.any(
        (a) =>
            a is Map && a['name'] == 'ReTrace.apk' && a['state'] == 'uploaded',
      )) {
    return null;
  }
  final current = _parts(installed);
  final latest = _parts(tag);
  if (current == null || latest == null) return null;
  for (var i = 0; i < current.length; i++) {
    if (latest[i] != current[i]) {
      return (newerTag: latest[i] > current[i] ? tag : null);
    }
  }
  return (newerTag: null);
}

Future<UpdateResult?> checkForUpdate() async {
  final client = http.Client();
  try {
    final info = await PackageInfo.fromPlatform();
    final response = await client
        .get(
          Uri.parse(
            'https://api.github.com/repos/relzabari/ReTrace/releases/latest',
          ),
          headers: {
            'User-Agent': 'ReTrace-Android',
            'Accept': 'application/vnd.github+json',
          },
        )
        .timeout(const Duration(seconds: 6));
    if (response.statusCode != 200) return null;
    final release = jsonDecode(utf8.decode(response.bodyBytes));
    return release is Map<String, dynamic>
        ? compareRelease(info.version, release)
        : null;
  } catch (_) {
    // Offline use and sign-in must not depend on GitHub availability.
    return null;
  } finally {
    client.close();
  }
}

Future<bool> offerUpdate(BuildContext context, String tag) async {
  final accepted = await showDialog<bool>(
    context: context,
    builder: (dialog) => Directionality(
      textDirection: TextDirection.rtl,
      child: AlertDialog(
        title: const Text('עדכון זמין ל־ReTrace'),
        content: Text(
          'גרסה ${tag.replaceFirst('v', '')} זמינה להורדה. לאחר ההורדה פתחו את הקובץ ReTrace.apk ואשרו את העדכון ב־Android.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(dialog, false),
            child: const Text('לא עכשיו'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(dialog, true),
            child: const Text('הורדת העדכון'),
          ),
        ],
      ),
    ),
  );
  if (accepted != true || !context.mounted) return false;
  try {
    await const MethodChannel(
      'retrace/updates',
    ).invokeMethod<void>('download', tag);
    return true;
  } on PlatformException {
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'לא ניתן לפתוח את ההורדה. אפשר להוריד את האפליקציה מאתר ReTrace.',
          ),
        ),
      );
    }
    return false;
  }
}
