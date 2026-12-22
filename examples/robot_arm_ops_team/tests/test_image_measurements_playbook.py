import hashlib
import sys

import pytest
from PIL import Image, UnidentifiedImageError


@pytest.fixture(scope="module")
def example(playbook_example):
    return playbook_example("image_measurements")


def observation(revision, x, gap, **overrides):
    # Synthetic capture metadata and an independently observed signed gap in reference widths
    context = {
        "source": "phone",
        "simulated": False,
        "captured_at": f"2026-01-01T00:00:0{revision}.000Z",
        "state_revision": revision,
        "arm_landmarks_mm": {"fixed_tip": {"x": x, "y": 40, "z": 95}},
    }
    return context | overrides, gap


def forecast(example, frames, dx=20, **options):
    settings = {"stable": True, "gap_error": 0.01, "mm_error": 2}
    return example.forecast_gap(frames, "fixed_tip", {"x": dx, "y": 0, "z": 0}, **(settings | options))


def test_original_jpeg_measurements_feed_the_gap_forecast(example, tmp_path, monkeypatch):
    monkeypatch.setenv("INPUT_DIR", str(tmp_path))
    for filename, x in (("before.jpg", 50), ("file-abc-after.jpg", 60)):
        frame = Image.new("L", (180, 100), 255)
        frame.paste(0, (x, 50, x + 30, 80))
        frame.paste(80, (130, 50, 160, 80))
        frame.save(tmp_path / filename)
    before, after = (example.open_frame(name) for name in ("before.jpg", "after.jpg"))
    tip = example.track(before, after, (50, 50))
    edge = example.track(before, after, (130, 50))
    assert tip == (60, 50) and edge == (130, 50)
    frames = [observation(1, 80, 50 - 130), observation(2, 100, tip[0] - edge[0])]
    low, high = forecast(example, frames, gap_error=1)
    assert low < -60 < high


def test_image_example_rejects_missing_ambiguous_and_invalid_files(example, tmp_path, monkeypatch):
    monkeypatch.setenv("INPUT_DIR", str(tmp_path))
    image = Image.new("L", (8, 8))
    image.save(tmp_path / "unrelated-photo.jpg")
    with pytest.raises(ValueError, match="one matching original"):
        example.open_frame("photo.jpg")
    image.save(tmp_path / "file-abc-photo.jpg")
    image.save(tmp_path / "file-xyz-photo.jpg")
    with pytest.raises(ValueError, match="one matching original"):
        example.open_frame("photo.jpg")
    image.save(tmp_path / "other.jpg", format="GIF")
    with pytest.raises(UnidentifiedImageError):
        example.open_frame("other.jpg")


def test_renamed_capture_matches_original_bytes_and_never_guesses(example, tmp_path, monkeypatch):
    monkeypatch.delenv("INPUT_DIR", raising=False)
    files = tmp_path.iterdir

    def mounted_files(folder):
        assert folder.as_posix() == "/mnt/data"
        return files()

    monkeypatch.setattr(type(tmp_path), "iterdir", mounted_files)
    Image.new("L", (8, 8), 10).save(tmp_path / "view.jpg")
    original = tmp_path / "file-opaque"
    Image.new("L", (8, 8), 90).save(original, format="JPEG")
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    assert example.open_frame("view.jpg", digest).getpixel((0, 0)) == 90
    original.unlink()
    with pytest.raises(ValueError, match="capture bytes"):
        example.open_frame("view.jpg", digest)


def test_container_file_names_distinguish_request_and_tool_files(example, tmp_path, monkeypatch):
    monkeypatch.setenv("INPUT_DIR", str(tmp_path))
    Image.new("L", (8, 8), 42).save(tmp_path / ("a" * 32 + "-view.png"))
    assert example.open_frame("view.png").getpixel((0, 0)) == 42
    pdf = tmp_path / "file-abc-tool-manual.pdf"
    pdf.touch()
    assert example.attachment_path("tool-manual.pdf") == pdf
    with pytest.raises(ValueError, match="one matching original"):
        example.attachment_path("manual.pdf")


def test_missing_pillow_does_not_disable_file_lookup(playbook_example, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setenv("INPUT_DIR", str(tmp_path))
    reference = playbook_example("image_measurements")
    pdf = tmp_path / "manual.pdf"
    pdf.touch()
    assert reference.attachment_path("manual.pdf") == pdf


def test_image_tracking_rejects_ambiguous_and_unreliable_matches(example):
    before = Image.new("L", (80, 80), 255)
    assert example.track(before, before, (40, 40)) is None
    before.paste(0, (38, 38, 43, 43))
    after = Image.new("L", before.size, 255)
    assert example.track(before, after, (40, 40)) is None
    after.paste(0, (62, 38, 67, 43))
    assert example.track(before, after, (40, 40)) is None  # Best match at search boundary
    after.paste(0, (18, 38, 23, 43))
    assert example.track(before, after, (40, 40)) is None  # Two identical candidates
    assert example.track(before, after, (2, 2)) is None
    assert example.track(before, after.crop((0, 0, 79, 80)), (40, 40)) is None


def test_prediction_error_changes_the_preferred_preview_at_the_same_final_gap(example):
    frames = [observation(1, 80, 1.40), observation(2, 100, 1.00), observation(3, 120, 0.40)]
    low, high = forecast(example, frames[:2])
    assert (low, high) == pytest.approx((0.48, 0.70), abs=0.005)
    observed = frames[-1][1]
    assert observed < low
    assert observed - (low + high) / 2 == pytest.approx(-0.19, abs=0.005)

    def scores(history):
        return {dx: max(map(abs, forecast(example, history, dx))) for dx in (14, 20)}

    # Same last frame. A consistent response favors the longer preview.
    consistent = [observation(1, 80, 1.20), observation(2, 100, 0.80), frames[-1]]
    initial = scores(consistent)
    assert initial[20] < initial[14]
    assert scores(frames) == pytest.approx({14: 0.20, 20: 0.37}, abs=0.005)
    for dx in (14, 20):
        low, high = forecast(example, frames, dx)
        assert low < 0 < high  # Neither qualifies where crossing is prohibited


def test_visual_prediction_respects_tip_direction_and_uncertainty(example):
    frames = [observation(1, 0, -1.0), observation(2, 20, -0.6)]
    low, high = forecast(example, frames, 10)
    assert low < -0.4 < high < 0
    wider = forecast(example, frames, 10, gap_error=0.05, mm_error=3)
    assert wider[0] < low and wider[1] > high
    for dx in (-10, 0, 2, 21, float("inf")):
        assert forecast(example, frames, dx) is None
    assert forecast(example, [*frames, observation(3, 40, -0.9)]) is None
    for options in ({"stable": False}, {"mm_error": 1}, {"gap_error": 0}, {"gap_error": 0.25}):
        assert forecast(example, frames, **options) is None


def test_changed_or_missing_evidence_requires_a_fresh_visual_baseline(example):
    first = observation(1, 80, 1.0)
    assert forecast(example, [first]) is None
    second, gap = observation(2, 100, 0.6)
    for key in second:
        incomplete = {k: v for k, v in second.items() if k != key}
        assert forecast(example, [first, (incomplete, gap)]) is None
    for change in (
        {"source": "webcam"},
        {"captured_at": first[0]["captured_at"]},
        {"state_revision": 1},
        {"simulated": True},
        {"arm_landmarks_mm": None},
        {"arm_landmarks_mm": {"moving_tip": {"x": 100, "y": 40, "z": 95}}},
        {"arm_landmarks_mm": {"fixed_tip": {"x": 100, "y": 46, "z": 95}}},
    ):
        assert forecast(example, [first, observation(2, 100, 0.6, **change)]) is None
    for gap in (None, float("nan"), 0.99):
        assert forecast(example, [first, observation(2, 100, gap)]) is None
    fresh = [observation(3, 80, 1.0, source="webcam"), observation(4, 100, 0.6, source="webcam")]
    assert forecast(example, fresh) is not None
