import os, unittest, tempfile, tomllib
from pathlib import Path
from unittest.mock import patch
import runner as app

class TestTemplate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.root = root
        self.game = root / "game"
        p = patch.multiple(app, ROOT=root, GAME=self.game)
        p.start()
        self.addCleanup(p.stop)
        for file in app.REQUIRED:
            src = root / "in" / file
            src.parent.mkdir(exist_ok=True, parents=True)
            src.write_bytes(b"test")

    @patch.object(app, "recover_shutdown", return_value=None)
    def test_bootstrap(self, _recover):
        app.copy_files(self.root/"in",self.game)
        with patch.dict(os.environ, S1_IMPORT=""), patch.object(app, "supervise") as launch:
            old = os.umask(0o007)
            try:
                app.run(38465,38465,27026)
            finally:
                os.umask(old)
        args = launch.call_args.args[0]
        self.assertIn("127.0.0.1:38465:38465/udp",args)
        self.assertIn("127.0.0.1:38465:38465/tcp",args)
        cfg = self.game / "UserData/server_config.toml"
        old = cfg.read_text()
        self.assertFalse(tomllib.loads(old)["publicListing"]["publicListingEnabled"])
        with self.assertRaises(ValueError):
            app.configure(38466,27026)
        self.assertEqual(old, cfg.read_text())

    @patch("subprocess.run")
    @patch("subprocess.check_output")
    def test_restart_after_interrupted_shutdown(self, out, run):
        import json
        out.return_value = "existing"
        with self.assertRaises(ValueError):
            app.recover_shutdown()
        user = self.game/"UserData"
        user.mkdir(parents=True)
        (user/"amp-shutdown.request").write_bytes(b"shutdown")
        mount = dict(Type="bind", Source="other", Destination="/home/steam/game")
        info = dict(Name="/"+app.container_name(), Config=dict(Image=app.IMAGE), Mounts=[mount])
        out.side_effect = ["existing", json.dumps([info])]
        with self.assertRaises(ValueError):
            app.recover_shutdown()
        run.assert_not_called()
        mount["Source"] = str(self.game)
        out.side_effect = ["existing", json.dumps([info])]
        app.recover_shutdown()
        run.assert_called_once_with([app.DOCKER,"stop","--time","15","existing"],check=True,timeout=45)

    def test_missing_install(self):
        with self.assertRaises(ValueError):
            app.verify_game(self.game)

    def test_per_instance_memory(self):
        cfg = self.root / "hyland-test.Example1" / "memory-gib"
        cfg.parent.mkdir()
        self.assertEqual(app.memory_gib("", self.root), 9)
        self.assertEqual(app.memory_gib("Example1", self.root), 9)
        cfg.write_text("12\n")
        self.assertEqual(app.memory_gib("Example1", self.root), 12)
        self.assertEqual(app.memory_gib("Example2", self.root), 9)
        for val in ("0", "13", "-1", "12g", "8 -v", "unlimited"):
            cfg.write_text(val)
            with self.assertRaises(ValueError):
                app.memory_gib("Example1", self.root)

    def test_managed_files(self):
        import json
        app.copy_files(self.root/"in",self.game)
        addon = self.root/"objects"
        addon.mkdir()
        name = "Plugins/Optional.dll"
        target = self.game/name
        data = self.root/"in"/app.REQUIRED[0]
        sha = app.digest(data)
        (addon/sha).write_bytes(data.read_bytes())
        spec = self.root/"addons.json"
        for bad in ("../bad.dll", "Plugins/../bad.dll", "Mods/DedicatedServerMod_x.dll"):
            spec.write_text(json.dumps({"files":{bad:sha}}))
            with self.assertRaises(ValueError):
                app.managed_addons(self.root)
        spec.write_text(json.dumps({"files":{name:sha}}))
        user = self.game/"UserData"
        user.mkdir()
        (user/"save").write_bytes(b"saved")
        app.managed_addons(self.root)
        app.managed_addons(self.root)
        self.assertEqual(app.digest(target), sha)
        self.assertEqual(len(list(self.root.glob("before-addons-*/UserData/save"))), 1)
        target.write_bytes(b"my change")
        spec.write_text('{"files":{}}')
        with self.assertRaises(ValueError):
            app.managed_addons(self.root)
        self.assertEqual(target.read_bytes(), b"my change")
        target.write_bytes(data.read_bytes())
        app.managed_addons(self.root)
        self.assertFalse(target.exists())

    def test_import_fences(self):
        with self.assertRaises(ValueError):
            app.import_stage("../anything")
        (self.root/"in"/"Mods").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            app.copy_files(self.root/"in",self.game)

    def test_mod_upload(self):
        mods = self.root / "mods"
        mods.mkdir()
        f = mods / "MyMod.dll"
        f.write_bytes(b"one")
        app.copy_files(mods, self.game/"Mods", True)
        f.write_bytes(b"two")
        app.copy_files(mods, self.game/"Mods", True)
        self.assertEqual((self.game/"Mods"/f.name).read_bytes(),b"two")
        (mods / "bad.sh").touch()
        with self.assertRaises(ValueError):
            app.copy_files(mods, self.game/"Mods", True)

    def test_entrypoint_does_not_trigger_upstream_process_guard(self):
        import json, re, subprocess
        self.assertNotIn("Schedule I.exe", app.BOOT)
        subprocess.run(["bash", "-n"], input=app.BOOT, text=True, check=True)
        manifest = json.loads((Path(__file__).resolve().parent / "manifest.json").read_bytes())
        self.assertEqual(manifest["repotype"], "AppTemplates")
        for name in re.findall(r"hyland[a-z]+\.json", (Path(__file__).resolve().parent / "hyland.kvp").read_text()):
            self.assertTrue(json.loads((Path(__file__).resolve().parent / name).read_bytes()))

    def test_lan_opt_in(self):
        key = "Example1"
        folder = self.root/("hyland-test." + key)
        folder.mkdir()
        def bindings():
            return app.bindings(key,38465,38465,27026,self.root)
        self.assertEqual(len(bindings()), 6)
        cfg = folder / "lan-ip"
        for ip in ("0.0.0.0", "8.8.8.8", "::", "127.0.0.2"):
            cfg.write_text(ip)
            with self.assertRaises(ValueError):
                bindings()
        cfg.write_text("192.168.42.9")
        args = bindings()
        self.assertIn("192.168.42.9:38465:38465/udp", args)
        self.assertIn("192.168.42.9:38465:38465/tcp", args)
        self.assertIn("192.168.42.9:27026:27026/udp", args)
        self.assertNotIn("0.0.0.0", " ".join(args))
