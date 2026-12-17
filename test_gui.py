"""Preset storage and GTK panel regression tests. Never touches the real service/config."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

os.environ['KINECT_WEBCAM_APP_ID'] = 'local.manu.KinectWebcam.Tests'
source = os.environ.get('KINECT_GUI_SOURCE', str(Path(__file__).with_name('kinect-webcam-app')))
loader = importlib.machinery.SourceFileLoader('kinect_gui', source)
spec = importlib.util.spec_from_loader(loader.name, loader)
m = importlib.util.module_from_spec(spec)
loader.exec_module(m)


def fake_audio(**changes):
    state = {"ready": True, "source_name": "mic", "source_desc": "Desk mic", "sink_name": "hdmi",
             "sink_desc": "HDMI", "sink_ids": {"hdmi": 7, "compartir_meet": 36},
             "ids": {"meet_mix": 44, "meet_mix_sink": 45, "compartir_meet": 36, "mic_to_meet_out": 47,
                     "share_to_meet_out": 51, "share_to_me_out": 53},
             "speakers_loop": False,
             "mic_percent": 100, "mic_muted": False, "share_percent": 100, "share_muted": True}
    state.update(changes)
    return state


class AudioFunctionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for key, value in {'AUDIO_STATE_PATH': Path(self.tmp.name) / 'audio.json',
                           'audio_command': unittest.mock.Mock(),
                           'audio_metadata': unittest.mock.Mock()}.items():
            p = patch.object(m, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_send_remembers_real_output_and_restore_returns_to_it(self):
        with patch.object(m, 'read_audio_state', return_value=fake_audio()):
            m.send_system_sound_to_mix()
        m.audio_metadata.assert_called_once_with('53', 'target.object', 'hdmi')  # speakers keep playing on hdmi
        m.audio_command.assert_called_with('set-default', '36')
        self.assertEqual(m.read_previous_sink(), 'hdmi')
        with patch.object(m, 'read_audio_state', return_value=fake_audio(sink_name='compartir_meet')):
            m.send_system_sound_to_mix()  # pressing twice must not overwrite the real output
            self.assertEqual(m.read_previous_sink(), 'hdmi')
            m.restore_system_output()
        m.audio_command.assert_called_with('set-default', '7')
        m.audio_metadata.assert_called_with('-d', '53', 'target.object')  # loop follows the default again
        self.assertIsNone(m.read_previous_sink())

    def test_restore_without_a_valid_previous_output_changes_nothing(self):
        with patch.object(m, 'read_audio_state', return_value=fake_audio(sink_name='compartir_meet')):
            with self.assertRaises(ValueError):
                m.restore_system_output()
        m.audio_command.assert_not_called()

    def test_speakers_are_pinned_before_the_default_output_changes(self):
        order = unittest.mock.Mock()
        m.audio_metadata.side_effect = lambda *a: order.pin(*a)
        m.audio_command.side_effect = lambda *a: order.default(*a)
        with patch.object(m, 'read_audio_state', return_value=fake_audio()):
            m.send_system_sound_to_mix()
        self.assertEqual([c[0] for c in order.mock_calls], ['pin', 'default'])

    def test_repin_fixes_a_silent_speakers_loop_from_the_saved_output(self):
        m.write_json_atomic(m.AUDIO_STATE_PATH, {"version": 1, "previous_sink": "hdmi"})
        with patch.object(m, 'read_audio_state', return_value=fake_audio(sink_name='compartir_meet', speakers_loop=True)):
            m.repin_speakers()
        m.audio_metadata.assert_called_once_with('53', 'target.object', 'hdmi')

    def test_send_refuses_when_meet_mix_is_missing(self):
        with patch.object(m, 'read_audio_state', return_value={"ready": False}):
            with self.assertRaises(ValueError):
                m.send_system_sound_to_mix()
        m.audio_command.assert_not_called()


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'presets.json'
        self.patcher = patch.object(m, 'PRESETS_PATH', self.path)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS}

    def test_round_trip_multiple_unicode_names(self):
        self.assertEqual(m.read_presets(), {})
        m.save_preset(' Día / cálido ', self.cfg)
        changed = {**self.cfg, 'look': 'noir', 'gamma': 1.7, 'lut_preset': 'golden_hour'}
        m.save_preset('Noche', changed)
        self.assertEqual(m.read_presets(), {'Día / cálido': self.cfg, 'Noche': changed})
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ['presets.json'])

    def test_duplicate_and_bad_values_preserve_original(self):
        m.save_preset('Original', self.cfg)
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            m.save_preset('Original', {**self.cfg, 'gamma': 2})
        for key, value in [('gamma', float('nan')), ('gain', 9), ('look', 'noir\ngain = 4'),
                           ('mirror', .5), ('exposure', 'oops')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.save_preset('Invalid', {**self.cfg, key: value})
        for name in (' ', 'x' * 81, 'line\nbreak'):
            with self.assertRaises(ValueError):
                m.save_preset(name, self.cfg)
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_file_is_not_overwritten(self):
        for raw in ('broken', '[]', '{"version": 2, "presets": {}}',
                    '{"version": 1, "presets": {"Incomplete": {}}}'):
            self.path.write_text(raw)
            with self.assertRaises(ValueError):
                m.save_preset('New', self.cfg)
            self.assertEqual(self.path.read_text(), raw)

    def test_twenty_distinct_valid_factory_presets(self):
        import json
        self.assertEqual(len(m.FACTORY_RECIPES), 20)
        self.assertEqual(len(m.FACTORY_PRESETS), 20)
        self.assertEqual(len({json.dumps(cfg, sort_keys=True) for cfg in m.FACTORY_PRESETS.values()}), 20)
        for name, cfg in m.FACTORY_PRESETS.items():
            with self.subTest(preset=name):
                self.assertEqual(m.validate_preset(cfg), cfg)
                self.assertIn(cfg['look'], dict(m.FALLBACK_LOOKS))
                self.assertIn(cfg['lut_preset'], ['none'] + list(dict(m.FALLBACK_LUTS)))
                self.assertEqual(cfg['lut'], '')
        self.assertFalse(self.path.exists())

    def test_delete_personal_preset_keeps_recoverable_backup(self):
        m.save_preset('Natural', self.cfg)
        m.save_preset('Keep', self.cfg)
        before = self.path.read_bytes()
        backup = m.delete_preset('Natural')
        self.assertEqual(backup.read_bytes(), before)
        self.assertEqual(m.read_presets(), {'Keep': self.cfg})
        self.assertIn('Natural', m.FACTORY_PRESETS)
        with self.assertRaises(ValueError):
            m.delete_preset('Missing')

    def test_delete_refuses_corrupt_personal_file(self):
        self.path.write_text('corrupt')
        with self.assertRaises(ValueError):
            m.delete_preset('Natural')
        self.assertEqual(self.path.read_text(), 'corrupt')

    def test_failed_delete_write_keeps_original_and_backup(self):
        m.save_preset('Keep', self.cfg)
        before = self.path.read_bytes()
        with patch.object(m, 'write_json_atomic', side_effect=OSError('disk error')):
            with self.assertRaises(OSError):
                m.delete_preset('Keep')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(next(self.path.parent.glob('presets.json.bak-*')).read_bytes(), before)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        m.Gtk.init_check()
        if m.Gdk.Display.get_default() is None:
            raise unittest.SkipTest('A graphical session is required for panel tests')
        m.Adw.init()
        cls.app = m.App()
        cls.app.register(None)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for key, value in {
            'PRESETS_PATH': Path(self.tmp.name) / 'presets.json',
            'UI_SETTINGS_PATH': Path(self.tmp.name) / 'ui.json',
            'CONFIG_PATH': Path(self.tmp.name) / 'camera.conf',
            'service_active': lambda: False, 'service_enabled': lambda: False,
            'kinect_connected': lambda: True,
            'AUDIO_STATE_PATH': Path(self.tmp.name) / 'audio.json',
            'read_audio_state': lambda: fake_audio(),
            'audio_command': unittest.mock.Mock(),
            'audio_metadata': unittest.mock.Mock(),
            'list_looks': lambda: m.FALLBACK_LOOKS,
            'list_luts': lambda: m.FALLBACK_LUTS,
        }.items():
            p = patch.object(m, key, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(m, 'systemctl')
        self.ctl = p.start()
        self.addCleanup(p.stop)
        p = patch.object(m, 'Preview')
        p.start()
        self.addCleanup(p.stop)
        scheme = m.Adw.StyleManager.get_default().get_color_scheme()
        self.addCleanup(m.Adw.StyleManager.get_default().set_color_scheme, scheme)
        self.win = m.Window(self.app)
        self.addCleanup(self.cleanup_window)

    def cleanup_window(self):
        self.win.on_close()
        self.win.destroy()

    def test_initial_groups_and_no_config_write(self):
        self.assertEqual([e.get_expanded() for e in self.win.group_expanders], [True, False, True, False, False, False])
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()
        for expander in self.win.group_expanders:
            expander.set_expanded(not expander.get_expanded())
        self.assertEqual([e.get_expanded() for e in self.win.group_expanders], [False, True, False, True, True, True])

    def test_open_starts_camera_but_does_not_enable_login(self):
        with patch.object(self.win, '_run_async') as run:
            self.app.do_activate()
            run.assert_called_once_with('start', m.SERVICE)
        with patch.object(self.win, '_run_async') as run, patch.object(m, 'service_active', return_value=True):
            self.app.do_activate()
            run.assert_not_called()
        self.assertFalse(self.win.login_row.get_active())

    def test_save_dialog_and_load_full_settings_once(self):
        w = self.win
        w.gamma_row.set_value(1.8)
        w.look_row.set_selected(3)
        w.manual_row.set_active(True)
        w.ms_row.set_value(35)
        w.on_save_preset(None)
        dialog = w.get_visible_dialog()
        self.assertIsNotNone(dialog)
        dialog.get_extra_child().set_text('Studio cálido')
        dialog.emit('response', 'save')
        dialog.close()
        saved = m.read_presets()['Studio cálido']
        self.assertEqual(saved['gamma'], 1.8)
        self.assertEqual(saved['look'], 'bw')
        self.assertEqual(saved['exposure_ms'], 35)
        w.gamma_row.set_value(.5)
        w.look_row.set_selected(0)
        w.preset_row.set_selected(0)
        w.preset_row.set_selected(w._preset_entries.index(('user', 'Studio cálido')))
        self.assertEqual(w._collect(), saved)
        self.assertEqual(w._apply_source, 0)
        self.assertEqual(m.read_config(), saved)
        self.ctl.assert_called_once_with('kill', '-s', 'HUP', m.SERVICE)

    def test_invalid_or_missing_lut_does_not_change_config(self):
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'lut_preset': 'file', 'lut': '/missing/cube.file'}
        m.save_preset('Missing LUT', cfg)
        self.win._reload_presets('Missing LUT')
        self.win.on_load_preset(None)
        self.assertFalse(m.CONFIG_PATH.exists())
        m.PRESETS_PATH.write_text('corrupt')
        self.win.on_load_preset(None)
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()

    def test_card_headers_spacing_and_no_importer(self):
        for section in self.win.group_expanders:
            self.assertIsInstance(section, m.ControlSection)
            self.assertGreaterEqual(section.body.get_margin_top(), 18)
            self.assertGreaterEqual(section.body.get_margin_end(), 20)
            self.assertIsInstance(section.badge, m.Gtk.CenterBox)
            self.assertEqual(section.sign.get_icon_name(), 'list-remove-symbolic' if section.get_expanded() else 'list-add-symbolic')
            before = section.get_expanded()
            section.toggle.emit('clicked')
            self.assertNotEqual(section.get_expanded(), before)
        self.assertNotIn('file', dict(self.win._luts))
        self.assertFalse(hasattr(self.win, 'on_choose_lut'))
        self.assertFalse(hasattr(self.win, 'lut_row'))

    def test_select_autoloads_every_factory_preset_once(self):
        self.assertEqual(len(self.win._preset_entries), 21)
        for index, (name, cfg) in enumerate(m.FACTORY_PRESETS.items(), 1):
            with self.subTest(preset=name):
                with patch.object(m, 'write_config', wraps=m.write_config) as writer:
                    self.win.preset_row.set_selected(index)
                    writer.assert_called_once_with(cfg)
                self.assertEqual(self.win._collect(), cfg)
                self.assertEqual(m.read_config(), cfg)
                self.assertEqual(self.win._apply_source, 0)
        self.assertFalse(m.PRESETS_PATH.exists())
        self.assertEqual(self.ctl.call_count, 20)

    def test_factory_presets_available_if_personal_file_is_corrupt(self):
        m.PRESETS_PATH.write_text('corrupt')
        self.win._reload_presets()
        self.win.preset_row.set_selected(1)
        self.assertEqual(m.read_config(), m.FACTORY_PRESETS['Natural'])
        self.assertEqual(m.PRESETS_PATH.read_text(), 'corrupt')

    def test_personal_name_can_match_factory_without_overwriting_it(self):
        changed = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Natural', changed)
        self.win._reload_presets('Natural')
        self.win.preset_row.set_selected(0)
        self.win.preset_row.set_selected(self.win._preset_entries.index(('user', 'Natural')))
        self.assertEqual(m.read_config(), changed)
        self.assertEqual(m.FACTORY_PRESETS['Natural']['gamma'], 1.0)
        self.win.preset_row.set_selected(1)
        self.assertEqual(m.read_config()['gamma'], 1.0)

    def test_refreshing_dropdown_never_applies_a_preset(self):
        changed = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Studio', changed)
        with patch.object(m, 'write_config', wraps=m.write_config) as writer:
            self.win._reload_presets('Studio')
            writer.assert_not_called()
            self.win.preset_row.set_selected(0)
            writer.assert_not_called()
            self.win.preset_row.set_selected(self.win._preset_entries.index(('user', 'Studio')))
            writer.assert_called_once_with(changed)
        self.assertFalse(hasattr(self.win, 'load_preset_button'))
        action = self.win.group_expanders[2].toggle.get_parent().get_last_child()
        self.assertEqual(action.get_label(), 'Save')

    def test_rendered_badges_are_centered_and_controls_have_right_inset(self):
        self.win.present()
        loop = m.GLib.MainLoop()
        m.GLib.timeout_add(300, lambda: (loop.quit(), False)[-1])
        loop.run()
        for section in self.win.group_expanders:
            with self.subTest(section=section.toggle.get_tooltip_text()):
                badge = section.badge
                self.assertEqual((badge.get_width(), badge.get_height()), (36, 36))
                ok, bounds = section.badge_icon.compute_bounds(badge)
                self.assertTrue(ok)
                self.assertAlmostEqual(bounds.get_x() + bounds.get_width()/2, badge.get_width()/2, delta=1)
                self.assertAlmostEqual(bounds.get_y() + bounds.get_height()/2, badge.get_height()/2, delta=1)
                ok, bounds = section.sign.compute_bounds(section)
                self.assertTrue(ok)
                self.assertGreaterEqual(section.get_width() - bounds.get_x() - bounds.get_width(), 20)
        previous, following = self.win.previous_preset_button, self.win.next_preset_button
        self.assertEqual((previous.get_width(), previous.get_height()), (following.get_width(), following.get_height()))
        self.assertGreaterEqual(previous.get_width(), 36)
        ok, left = previous.compute_bounds(self.win.preset_navigation)
        self.assertTrue(ok)
        ok, right = following.compute_bounds(self.win.preset_navigation)
        self.assertTrue(ok)
        self.assertGreaterEqual(right.get_x() - left.get_x() - left.get_width(), 6)


    def test_preset_arrows_browse_forward_and_back_without_wrapping(self):
        w = self.win
        self.assertFalse(w.previous_preset_button.get_sensitive())
        self.assertTrue(w.next_preset_button.get_sensitive())
        for index, cfg in enumerate(m.FACTORY_PRESETS.values(), 1):
            with patch.object(m, 'write_config', wraps=m.write_config) as writer:
                w.next_preset_button.emit('clicked')
                writer.assert_called_once_with(cfg)
            self.assertEqual(w.preset_row.get_selected(), index)
        self.assertFalse(w.next_preset_button.get_sensitive())
        with patch.object(m, 'write_config') as writer:
            w.next_preset_button.emit('clicked')
            writer.assert_not_called()
        for index in range(19, 0, -1):
            w.previous_preset_button.emit('clicked')
            self.assertEqual(w.preset_row.get_selected(), index)
        self.assertFalse(w.previous_preset_button.get_sensitive())
        with patch.object(m, 'write_config') as writer:
            w.previous_preset_button.emit('clicked')
            writer.assert_not_called()
        self.assertEqual(self.ctl.call_count, 39)

    def test_arrows_include_saved_presets_and_refresh_their_state(self):
        w = self.win
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Studio', cfg)
        w._reload_presets()
        w.preset_row.set_selected(20)
        self.assertTrue(w.next_preset_button.get_sensitive())
        w.next_preset_button.emit('clicked')
        self.assertEqual(w._collect(), cfg)
        self.assertFalse(w.next_preset_button.get_sensitive())
        w.previous_preset_button.emit('clicked')
        self.assertEqual(w._collect(), m.FACTORY_PRESETS['Moonlight'])

    def test_delete_requires_confirmation_and_cancel_preserves_data(self):
        w = self.win
        m.save_preset('Studio', {**m.DEFAULTS, **m.STRING_DEFAULTS})
        w._reload_presets('Studio')
        before = m.PRESETS_PATH.read_bytes()
        self.assertTrue(w.delete_preset_button.get_sensitive())
        w.delete_preset_button.emit('clicked')
        dialog = w.get_visible_dialog()
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.get_default_response(), 'cancel')
        self.assertEqual(m.PRESETS_PATH.read_bytes(), before)
        dialog.emit('response', 'cancel')
        dialog.close()
        self.assertEqual(m.PRESETS_PATH.read_bytes(), before)
        self.assertFalse(m.CONFIG_PATH.exists())
        self.ctl.assert_not_called()

    def test_confirm_delete_keeps_other_presets_and_current_image(self):
        w = self.win
        cfg = {**m.DEFAULTS, **m.STRING_DEFAULTS, 'gamma': 1.7}
        m.save_preset('Delete', cfg)
        m.save_preset('Keep', cfg)
        w._reload_presets()
        w.preset_row.set_selected(w._preset_entries.index(('user', 'Delete')))
        before = m.CONFIG_PATH.read_bytes()
        self.ctl.reset_mock()
        w.delete_preset_button.emit('clicked')
        dialog = w.get_visible_dialog()
        dialog.emit('response', 'delete')
        dialog.close()
        self.assertEqual(m.read_presets(), {'Keep': cfg})
        self.assertEqual(m.CONFIG_PATH.read_bytes(), before)
        self.assertEqual(w._collect(), cfg)
        self.assertEqual(w.preset_row.get_selected(), 0)
        self.assertFalse(w.delete_preset_button.get_sensitive())
        self.assertTrue(list(m.PRESETS_PATH.parent.glob('presets.json.bak-*')))
        self.ctl.assert_not_called()

    def test_factory_delete_is_disabled_and_handler_cannot_delete_it(self):
        w = self.win
        w.preset_row.set_selected(1)
        self.assertFalse(w.delete_preset_button.get_sensitive())
        w.on_delete_preset(None)
        self.assertIsNone(w.get_visible_dialog())
        self.assertIn('Natural', m.FACTORY_PRESETS)
        self.assertFalse(m.PRESETS_PATH.exists())

    def test_theme_toggle_roundtrip_and_window_restore(self):
        w = self.win
        for dark, name in ((True, 'dark'), (False, 'light')):
            w.theme_button.set_active(not dark)
            w.theme_button.set_active(dark)
            self.assertEqual(m.Adw.StyleManager.get_default().get_dark(), dark)
            self.assertEqual(m.read_ui_settings(), {'theme': name})
            self.assertEqual(w.theme_label.get_label(), 'Night' if dark else 'Day')
        restored = m.Window(self.app)
        try:
            self.assertFalse(restored.theme_button.get_active())
        finally:
            restored.on_close()
            restored.destroy()
        self.assertFalse(m.CONFIG_PATH.exists())
        self.assertFalse(m.PRESETS_PATH.exists())
        self.ctl.assert_not_called()

    def test_theme_manager_sync_does_not_write_preferences(self):
        manager = m.Adw.StyleManager.get_default()
        manager.set_color_scheme(m.Adw.ColorScheme.FORCE_LIGHT)
        self.assertFalse(self.win.theme_button.get_active())
        manager.set_color_scheme(m.Adw.ColorScheme.FORCE_DARK)
        self.assertTrue(self.win.theme_button.get_active())
        self.assertFalse(m.UI_SETTINGS_PATH.exists())
        self.assertFalse(m.CONFIG_PATH.exists())

    def test_invalid_theme_settings_are_safe_to_read(self):
        for raw in ('corrupt', '[]', '{"version":1,"theme":"invalid"}'):
            m.UI_SETTINGS_PATH.write_text(raw)
            self.assertEqual(m.read_ui_settings(), {})
            self.assertEqual(m.UI_SETTINGS_PATH.read_text(), raw)

    def test_audio_section_sits_below_webcam_and_starts_collapsed(self):
        titles = [s.toggle.get_child().get_first_child().get_next_sibling().get_first_child().get_label()
                  for s in self.win.group_expanders]
        self.assertEqual(titles, ['Webcam', 'Audio', 'Look', 'Colour LUT', 'Image', 'Camera'])
        self.assertFalse(self.win.audio_section.get_expanded())
        m.audio_command.assert_not_called()  # building the window never touches the audio

    def test_microphone_only_mode_warns_when_output_is_on_compartir(self):
        self.win._apply_audio_state(fake_audio(sink_name='compartir_meet', sink_desc='Compartir en Meet'))
        self.assertEqual(self.win.audio_mode_row.get_selected(), 0)
        self.assertFalse(self.win.system_level_row.get_sensitive())
        self.assertTrue(self.win.audio_out_icon.get_visible())
        self.assertEqual(self.win._audio_out_action, 'restore')

    def test_mixed_mode_asks_to_send_system_sound_until_output_is_routed(self):
        self.win._apply_audio_state(fake_audio(share_muted=False))
        self.assertEqual(self.win.audio_mode_row.get_selected(), 1)
        self.assertTrue(self.win.system_level_row.get_sensitive())
        self.assertEqual(self.win._audio_out_action, 'send')
        self.assertTrue(self.win.audio_out_icon.get_visible())
        self.win._apply_audio_state(fake_audio(share_muted=False, sink_name='compartir_meet'))
        self.assertEqual(self.win._audio_out_action, 'restore')
        self.assertFalse(self.win.audio_out_icon.get_visible())
        self.assertIn('Speakers', self.win.audio_out_row.get_subtitle())  # echo warning stays visible

    def test_self_looping_speakers_are_repaired_once(self):
        state = fake_audio(share_muted=False, sink_name='compartir_meet', speakers_loop=True)
        with patch.object(self.win, '_audio_do') as run:
            self.win._apply_audio_state(state)
            self.win._apply_audio_state(state)  # refresh runs every 2 s: do not repeat the repair
        run.assert_called_once_with(m.repin_speakers)
        with patch.object(self.win, '_audio_do') as run:
            self.win._apply_audio_state({**state, 'speakers_loop': False})
            self.win._apply_audio_state(state)  # a later loop is repaired again
        run.assert_called_once_with(m.repin_speakers)

    def test_nothing_to_fix_hides_the_action_button(self):
        self.win._apply_audio_state(fake_audio())
        self.assertIsNone(self.win._audio_out_action)
        self.assertFalse(self.win.audio_out_button.get_visible())
        self.assertEqual(self.win.audio_out_row.get_subtitle(), 'HDMI')

    def test_mode_switch_unmutes_the_share_path_and_hints_next_step(self):
        self.win._apply_audio_state(fake_audio())
        with patch.object(self.win, '_audio_do') as run:
            self.win.audio_mode_row.set_selected(1)
        work, hint = run.call_args.args
        self.assertIn('Send system sound', hint)
        work()
        m.audio_command.assert_called_once_with('set-mute', '51', '0')

    def test_applying_state_never_writes_back_to_audio(self):
        self.win._apply_audio_state(fake_audio(mic_muted=True, mic_percent=60))
        self.assertFalse(self.win.mic_on_row.get_active())
        self.assertEqual(self.win.mic_level_row.get_value(), 60)
        self.assertEqual(self.win._audio_volume_sources, {})
        m.audio_command.assert_not_called()

    def test_mic_level_is_sent_after_a_pause_and_flushes_on_close(self):
        self.win._apply_audio_state(fake_audio())
        with patch.object(self.win, '_audio_do') as run:
            self.win.mic_level_row.set_value(80)
            self.assertIn('mic_to_meet_out', self.win._audio_volume_sources)
            run.assert_not_called()
            self.win.on_close()  # a pending timer must be removed, not left behind
        self.assertEqual(self.win._audio_volume_sources, {})

    def test_missing_meet_mix_disables_the_controls_and_explains(self):
        self.win._apply_audio_state({"ready": False})
        for row in (self.win.audio_mode_row, self.win.mic_on_row, self.win.mic_level_row, self.win.system_level_row):
            self.assertFalse(row.get_sensitive())
        self.assertIn('not found', self.win.audio_mode_row.get_subtitle())

    def test_default_microphone_loop_is_called_out(self):
        self.win._apply_audio_state(fake_audio(source_name='meet_mix', source_desc='Meet Mix'))
        self.assertIn('loop', self.win.audio_mic_row.get_subtitle())

    def test_default_window_height_has_extra_room(self):
        self.assertEqual(tuple(self.win.get_default_size()), (1040, 1120))

    def test_close_flushes_pending_settings(self):
        self.win.gamma_row.set_value(1.6)
        self.assertNotEqual(self.win._apply_source, 0)
        self.win.on_close()
        self.assertEqual(m.read_config()['gamma'], 1.6)
        # Cleanup must not remove a timer twice.
        self.win._refresh_source = 0


if __name__ == '__main__':
    unittest.main(verbosity=2)
