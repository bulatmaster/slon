num activityTimestamp(Map<String, dynamic> row) {
    final value = row['lastActivity'];
    // A changed external history format or corrupted profile must not make
    // DateTime construction fail and take the whole sidebar down.
    if (value is! num || !value.isFinite || value <= 0 || value > 253402300799) return 0;
    return value;
  }

List<Map<String, dynamic>> sortByActivity(List<Map<String, dynamic>> windows) {
  final ordered = windows.indexed.toList()
    ..sort((a, b) {
      final byTime = activityTimestamp(b.$2).compareTo(activityTimestamp(a.$2));
      return byTime != 0 ? byTime : a.$1.compareTo(b.$1);
    });
  return ordered.map((entry) => entry.$2).toList();
}

/// Groups terminal activity timestamps (Unix seconds) using the device's calendar.
Map<String, List<Map<String, dynamic>>> activityGroups(
  List<Map<String, dynamic>> windows, {
  DateTime? now,
}) {
  final today = (now ?? DateTime.now()).toLocal();
  final start = DateTime(today.year, today.month, today.day);
  final yesterday = DateTime(today.year, today.month, today.day - 1);
  final week = DateTime(today.year, today.month, today.day - today.weekday + 1);
  final month = DateTime(today.year, today.month);
  final groups = <String, List<Map<String, dynamic>>>{
    'Сегодня': [],
    'Вчера': [],
    'На этой неделе': [],
    'В этом месяце': [],
    'Ранее': [],
    'Дата неизвестна': [],
  };
  final ordered = sortByActivity(windows);
  for (final row in ordered) {
    final value = activityTimestamp(row);
    final date = DateTime.fromMillisecondsSinceEpoch((value * 1000).toInt());
    final bucket = value <= 0 ? 'Дата неизвестна'
        : !date.isBefore(start) ? 'Сегодня'
        : !date.isBefore(yesterday) ? 'Вчера'
        : !date.isBefore(week) ? 'На этой неделе'
        : !date.isBefore(month) ? 'В этом месяце'
        : 'Ранее';
    groups[bucket]!.add(row);
  }
  groups.removeWhere((_, rows) => rows.isEmpty);
  return groups;
}
Map<String, List<Map<String, dynamic>>> projectGroups(List<Map<String, dynamic>> windows) {
  final groups = <String, List<Map<String, dynamic>>>{};
  for (final row in windows) {
    groups.putIfAbsent('${row['group']}', () => []).add(row);
  }
  final names = groups.keys.toList()
    ..sort((a, b) => '${groups[a]!.first['path']}'.compareTo('${groups[b]!.first['path']}'));
  return {for (final name in names) name: sortByActivity(groups[name]!)};
}
