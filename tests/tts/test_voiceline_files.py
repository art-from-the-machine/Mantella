"""Exercise the TTS-to-game file handoff without a running game or TTS server."""
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src import utils
from src.config.definitions.game_definitions import GameEnum
from src.tts.synthesization_options import SynthesizationOptions
from src.tts.ttsable import TTSable
from tests.tts.conftest import make_wav_bytes


class LocalTTS(TTSable):
    def change_voice(self, voice, *args):
        self._last_voice = voice

    def _synthesize_voiceline(self, voiceline, final_voiceline_file, synth_options):
        self.spoken = voiceline
        Path(final_voiceline_file).write_bytes(make_wav_bytes('PCM_16'))

    def _generate_voiceline_files(self, wav_file, voiceline, skip_lip_generation=False):
        path = Path(wav_file)
        path.with_suffix('.lip').write_text('placeholder' if skip_lip_generation else 'lip')
        if self._game.base_game == GameEnum.FALLOUT4:
            path.with_suffix('.fuz').write_text('fuz')


@pytest.fixture
def tts(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, 'get_tmp_dir', lambda: str(tmp_path))
    config = MagicMock(game=GameEnum.SKYRIM, lip_generation='enabled')
    return LocalTTS(config)


def speak(tts, text, voice='Guard', first=True):
    options = SynthesizationOptions(aggro=False, is_first_line_of_response=first)
    audio, played = tts.synthesize(voice, text, voice, voice, '', options)
    assert played is False
    assert utils.get_audio_duration(audio) > 0
    return Path(audio)


@pytest.mark.parametrize('text', [
    'Wait\u2014that\u2019s not what I said!',
    '守卫：' + '你听见了吗？' * 40,
    'A long line\nwith "quotes" and /slashes/...',
])
def test_dialogue_is_spoken_verbatim_but_not_used_as_a_path(tts, text):
    audio = speak(tts, text, voice='守卫: "City"')
    assert tts.spoken == text
    assert audio.parent == Path(tts._voiceline_folder) / 'save'
    assert re.fullmatch(r'[a-zA-Z0-9_-]+\.wav', audio.name)
    assert len(audio.name) < 100
    assert audio.with_suffix('.lip').read_text() == 'lip'


def test_full_line_and_voice_determine_the_saved_name(tts):
    prefix = 'Do you remember ' * 12
    first = speak(tts, prefix + 'the bridge?')
    other = speak(tts, prefix + 'the inn?')
    assert first != other
    assert first != speak(tts, prefix + 'the bridge?', voice='Innkeeper')
    assert speak(tts, 'one two', voice='three') != speak(tts, 'two', voice='three one')
    first.write_bytes(b'old recording')
    assert speak(tts, '  ' + prefix + 'the bridge?  ') == first
    assert first.read_bytes() != b'old recording'


@pytest.mark.parametrize('game,mode,first,lip,fuz', [
    (GameEnum.SKYRIM, 'lazy', True, False, False),
    (GameEnum.SKYRIM, 'lazy', False, True, False),
    (GameEnum.SKYRIM, 'disabled', False, False, False),
    (GameEnum.FALLOUT4, 'enabled', True, True, True),
    (GameEnum.FALLOUT4, 'disabled', True, False, True),
    (GameEnum.FALLOUT4, 'lazy', True, False, True),
])
def test_only_current_game_files_are_published(tts, game, mode, first, lip, fuz):
    tts._game = game
    tts._lip_generation_enabled = mode
    audio = speak(tts, 'Good morning.', first=first)
    assert audio.with_suffix('.lip').exists() is lip
    assert audio.with_suffix('.fuz').exists() is fuz


def test_repeat_cannot_pick_up_old_lip_or_fuz_files(tts):
    audio = speak(tts, 'Hello.')
    audio.with_suffix('.fuz').write_bytes(b'old fuz')
    (audio.parent.parent / 'out.fuz').write_bytes(b'left over')
    tts._lip_generation_enabled = 'disabled'
    assert speak(tts, 'Hello.') == audio
    assert not audio.with_suffix('.lip').exists()
    assert not audio.with_suffix('.fuz').exists()


def test_missing_save_directory_does_not_break_the_next_line(tts):
    # A failed move must not return the missing target or the reusable out.wav.
    (Path(tts._voiceline_folder) / 'save').rmdir()
    tts._game = GameEnum.FALLOUT4
    first = speak(tts, 'Over here!')
    second = speak(tts, 'Follow me.')
    assert first != second
    for path in (first, second):
        assert path.is_file()
        assert path.name != 'out.wav'
        assert path.with_suffix('.lip').read_text() == 'lip'
        assert path.with_suffix('.fuz').read_text() == 'fuz'


def test_streamed_line_preserves_the_playback_flag(tts, first_line_options, monkeypatch):
    def streamed(text, output, options):
        assert options.stream_first_line
        Path(output).write_bytes(make_wav_bytes('PCM_16'))
        return True

    monkeypatch.setattr(tts, 'tts_synthesize', streamed)
    audio, played = tts.synthesize('Guard', 'Welcome!', 'Guard', 'Guard', '', first_line_options)
    assert played is True
    assert utils.get_audio_duration(audio) > 0


def test_no_move_possible_propagates_the_error_to_the_tts_caller(tts, monkeypatch):
    def unavailable(*args):
        raise PermissionError('Cannot move audio')

    monkeypatch.setattr(Path, 'replace', unavailable)
    with pytest.raises(PermissionError, match='Cannot move audio'):
        speak(tts, 'Hello again.')
