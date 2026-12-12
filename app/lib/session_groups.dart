/// Groups known message activity timestamps (Unix seconds) using the device's calendar.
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
  num timestamp(Map<String, dynamic> row) =>
      row['lastActivity'] is num ? row['lastActivity'] as num : 0;
  final ordered = windows.indexed.toList()
    ..sort((a, b) {
      final byTime = timestamp(b.$2).compareTo(timestamp(a.$2));
      return byTime != 0 ? byTime : a.$1.compareTo(b.$1);
    });
  for (final (_, row) in ordered) {
    final value = timestamp(row);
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
