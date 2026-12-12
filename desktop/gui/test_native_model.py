from datetime import datetime
import json
import unittest
from unittest.mock import patch

import native_model as model


def pane(**values):
    defaults = dict(window_id='@1', window_index='1', window_name='Task', window_active='1',
                    pane_id='%1', pane_title='Prompt', pane_current_command='codex',
                    pane_current_path='/home/user/project', pane_start_command='bash',
                    pane_active='1', pane_left='31', pane_width='100', window_zoomed_flag='0')
    defaults.update(values)
    return model.SEPARATOR.join(defaults.get(field, '') for field in model.FIELDS)


class StateTest(unittest.TestCase):
    def test_activity_groups_include_collapsed_projects_and_order_newest_first(self):
        newest = datetime(2026, 12, 11, 18)
        earlier = datetime(2026, 12, 11, 9)
        yesterday = datetime(2026, 12, 10, 23)
        panes = [
            pane(window_id=f'@{index}', window_index=str(index),
                 window_activity=str(int(when.timestamp())) if when else '',
                 **{'@tabby_group': 'project'})
            for index, when in enumerate((earlier, yesterday, newest, None), 1)
        ]
        state = model.parse_state('\n'.join(panes), '@tabby_grp_collapsed_project 1')
        groups = model.sidebar_groups(state, 'activity', today=newest.date())
        self.assertEqual([group['name'] for group in groups],
                         ['Сегодня', 'Вчера', 'Дата неизвестна'])
        self.assertEqual([[w['id'] for w in group['windows']] for group in groups],
                         [['@3', '@1'], ['@2'], ['@4']])
        self.assertEqual(model.adjacent_visible_window(groups, '@1', 1), '@2')
        self.assertTrue(model.sidebar_groups(state, 'projects')[0]['collapsed'])

    def test_tab_cycling_follows_sidebar_groups_and_wraps(self):
        groups = [
            {'collapsed': False, 'windows': [{'id': '@8'}, {'id': '@9'}]},
            {'collapsed': True, 'windows': [{'id': '@2'}, {'id': '@3'}]},
            {'collapsed': False, 'windows': [{'id': '@5'}, {'id': '@6'}]},
        ]
        self.assertEqual(model.adjacent_visible_window(groups, '@9', 1), '@5')
        self.assertEqual(model.adjacent_visible_window(groups, '@5', -1), '@9')
        self.assertEqual(model.adjacent_visible_window(groups, '@6', 1), '@8')
        self.assertEqual(model.adjacent_visible_window(groups, '@8', -1), '@6')
        self.assertEqual(model.adjacent_visible_window(groups, '@2', 1), '@5')
        self.assertEqual(model.adjacent_visible_window(groups, '@2', -1), '@9')
        self.assertIsNone(model.adjacent_visible_window([], '@1', 1))

    def test_close_confirmation_selects_next_in_sidebar_order(self):
        before = {'groups': [{'collapsed': False, 'windows': [
            {'id': '@1'}, {'id': '@4'}, {'id': '@2'}]}]}
        after = {'groups': [{'collapsed': False, 'windows': [
            {'id': '@4'}, {'id': '@2'}]}]}
        with patch.object(model, 'snapshot', side_effect=[before, after]), \
             patch.object(model.subprocess, 'run'), \
             patch.object(model, 'tmux', side_effect=['projects|@1', 'projects|@2', '']) as tmux:
            model.close_popup_in_sidebar_order('socket', 'projects', '/dev/pts/1', '@1', ['popup'], {})
            tmux.assert_called_with('socket', 'switch-client', '-c', '/dev/pts/1', '-t', 'projects:@4')
        with patch.object(model, 'snapshot', side_effect=[before, before]), \
             patch.object(model.subprocess, 'run'), \
             patch.object(model, 'tmux', side_effect=['projects|@1', 'projects|@1']) as tmux:
            model.close_popup_in_sidebar_order('socket', 'projects', '/dev/pts/1', '@1', ['popup'], {})
            self.assertFalse(any('switch-client' in call.args for call in tmux.call_args_list))

    def test_groups_paths_tags_and_sidebar(self):
        paths = {'parent': '/work/foo', 'child': '/work/foo/child',
                 'sibling': '/work/foobar'}
        opts = '@tabby_project_tag_keys ' + json.dumps(json.dumps(paths)) + '\n'
        opts += '@tabby_grp_collapsed_child 1\n@slon_device desktop\n'
        panes = '\n'.join([
            pane(window_id='@3', window_index='3', pane_id='%3', window_active='0',
                 **{'@tabby_group': 'sibling'}),
            pane(window_id='@2', window_index='2', pane_id='%2', window_active='0',
                 **{'@tabby_group': 'child'}),
            pane(**{'@tabby_group': 'parent', '@slon_chat_tag': 'blue'}),
            pane(pane_id='%7', pane_active='0', pane_left='0', pane_width='30',
                 pane_start_command='exec tabby render sidebar -session X'),
        ])
        state = model.parse_state(panes, opts, {'/work/foo': 'red'})
        groups = state['groups']
        self.assertEqual([g['name'] for g in groups], ['parent', 'child', 'sibling'])
        self.assertEqual([g['depth'] for g in groups], [0, 1, 0])
        self.assertTrue(groups[1]['collapsed'])
        self.assertEqual(groups[0]['tag'], 'red')
        self.assertEqual(groups[0]['windows'][0]['tag'], 'blue')
        self.assertEqual(groups[0]['windows'][0]['title'], 'Prompt')
        self.assertEqual(state['sidebar']['width'], 30)

    def test_manual_title_and_active_content_pane(self):
        panes = '\n'.join([pane(pane_id='%3', pane_active='0'),
                           pane(pane_id='%4', pane_active='1', window_name='Fixed',
                                **{'@tabby_name_locked': '1'})])
        item = model.parse_state(panes, '')['groups'][0]['windows'][0]
        self.assertEqual(item['pane'], '%4')
        self.assertEqual(item['title'], 'Fixed')

    def test_custom_project_order(self):
        orders = model.configured_orders('groups:\n    - name: foo\n      order: -3\n'
                                         '    - order: 2\n      name: bar\nother:\n')
        self.assertEqual(orders, {'foo': -3, 'bar': 2})
        keys = {'foo': '/work/foo', 'bar': '/work/bar'}
        self.assertLess(model.group_sort_key('foo', keys, orders),
                        model.group_sort_key('bar', keys, orders))


if __name__ == '__main__':
    unittest.main()
