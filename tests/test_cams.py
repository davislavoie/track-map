"""Webcams: where a player keeps its still, and road camera names."""
from app.features import cams


def test_snapshot_addresses():
    assert cams.snapshot("https://player.brownrice.com/embed/stowesnowstake") == "https://player.brownrice.com/snapshot/stowesnowstake"
    assert cams.snapshot("https://www.youtube-nocookie.com/embed/VX9ANOUYO1k") == "https://i.ytimg.com/vi/VX9ANOUYO1k/hqdefault_live.jpg"
    assert cams.snapshot("https://www.youtube-nocookie.com/embed/live_stream?channel=UC1") is None      # a channel: no fixed video to take a still of
    assert cams.snapshot("https://g1.ipcamlive.com/player/player.php?alias=abc") == "https://g1.ipcamlive.com/player/snapshot.php?alias=abc"
    assert cams.snapshot("https://x.example/netcam.jpg", "image") == "https://x.example/netcam.jpg"
    assert cams.snapshot("https://manage.hdrelay.com/webPlayer/iframe/123") is None


def test_every_resort_cam_has_a_place_and_a_way_to_watch():
    for c in cams.own_cams():
        assert c["lat"] and c["lon"] and c["label"] and c["group"]
        assert c["player"] or c["still"] or c["page"]


def test_road_names_read_well():
    assert cams.tidy("WATERBURY I-89 North") == "Waterbury I-89 North"
    assert cams.tidy("Springfield VT-11 NH Border CCTV") == "Springfield VT-11 NH Border"
    assert cams.tidy("I-89 South Burlington Exit-14 CCTV-3") == "I-89 South Burlington Exit-14"
    assert cams.tidy("Waterbury 1-89 Exit 10") == "Waterbury I-89 Exit 10"


def test_still_is_small(tmp_path):
    import io
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (1920, 1080), (90, 120, 150)).save(b, "JPEG")
    out = Image.open(io.BytesIO(cams.small(b.getvalue())))
    assert out.size == (360, 202)
