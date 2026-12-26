"""Saved manual order for the Downloads tab."""
from aurorax.storage.download_order import DownloadOrderStore


def test_download_order_roundtrip_per_folder_and_rename(tmp_path):
    path = tmp_path / "download_order.json"
    folder = tmp_path / "downloads"
    other = tmp_path / "other"
    store = DownloadOrderStore(path)
    assert store.order_for(folder) == ()

    assert store.set_order(folder, ["b.mp4", "Sub/a.mp4", "b.mp4", "bad/../x.mp4"])
    assert store.order_for(folder) == ("b.mp4", "Sub/a.mp4")
    assert store.rename(folder, "Sub/a.mp4", "Sub/c.mp4")
    assert store.order_for(folder) == ("b.mp4", "Sub/c.mp4")
    assert store.set_order(other, ["z.mp4"])
    assert store.order_for(folder) == ("b.mp4", "Sub/c.mp4")
    assert store.order_for(other) == ("z.mp4",)

    reopened = DownloadOrderStore(path)
    assert reopened.order_for(folder) == ("b.mp4", "Sub/c.mp4")
    assert reopened.order_for(other) == ("z.mp4",)
    assert reopened.clear(folder)
    assert reopened.order_for(folder) == ()
    assert reopened.order_for(other) == ("z.mp4",)


def test_download_order_ignores_invalid_entries_and_quarantines_corrupt(tmp_path):
    path = tmp_path / "download_order.json"
    store = DownloadOrderStore(path)
    folder = tmp_path / "downloads"

    assert store.clear(folder)
    path.write_text("{broken json", encoding="utf-8")
    reopened = DownloadOrderStore(path)
    assert reopened.order_for(folder) == ()
    assert (tmp_path / "download_order.json.corrupt").is_file()
    assert not path.exists()

    import json

    path.write_text(
        json.dumps({
            "schema": 1,
            "orders": {
                str(folder.resolve()): [
                    "ok.mp4", 7, "", "../escape.mp4", "ok.mp4", "/abs.mp4",
                ],
                "/bad": "not a list",
            },
        }),
        encoding="utf-8",
    )
    loaded = DownloadOrderStore(path)
    assert loaded.order_for(folder) == ("ok.mp4",)
    assert loaded.order_for("/bad") == ()
