import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("repair", Path(__file__).parents[1]/"repair.py")
repair = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repair)

class ReferenceTests(unittest.TestCase):
    def fixture(self):
        path = "/example/photo/测试/@eaDir/sample.MOV/SYNOPHOTO_FILM_H.mp4"
        template = (
            "22 serialization::archive 19 0 0 0 0 2 1 2\n"
            f"0 0 2 0 {len(path.encode())} {path} 0  0  "
            "19 1970-01-01 00:00:00 19 2024-01-01 10:00:00 19 2024-01-02 10:00:00 "
            "5.000000000e+00 128000 2128000 2000000 30 1 44100 2 1024 576 1330000 "
            "0 0 0 0 4 h264 3 mp4 0 -99 6 aac_lc 0  0  3 mp4 1 0 0 0 0 6 1 1\n"
            "1 0 0 -99 0 0 0 0 0 10 1 1\n"
            "2 0 0 1024 576 0 0 0.000000000e+00 0.000000000e+00 0.000000000e+00 0.000000000e+00\n"
        )
        return path,template

    def test_byte_length_and_dimensions(self):
        path,t=self.fixture()
        spans=repair.parse_reference(t,path,1330000,(1024,576))
        new="/example/photo/另一份.MOV"
        changed=repair.patch_spans(t,spans,{"path":f"{len(new.encode())} {new}","dims":"576 1024",
                                           "mtime":"2025-02-03 11:22:33","audio":"0 "})
        self.assertNotIn(path,changed)
        self.assertIn("2 0 0 576 1024 0 0",changed)
        self.assertIn("19 2025-02-03 11:22:33",changed)

    def test_reject_unexpected_size(self):
        path,t=self.fixture()
        with self.assertRaises(repair.Skip):
            repair.parse_reference(t,path,42,(1024,576))

    def test_reject_archive_version(self):
        path,t=self.fixture()
        with self.assertRaises(repair.Skip):
            repair.parse_reference(t.replace("archive 19","archive 20"),path,1330000,(1024,576))

    def test_scale_no_upscale(self):
        self.assertEqual(repair.dims(1080,1920),(576,1024))
        self.assertEqual(repair.dims(1920,1080),(1024,576))
        self.assertEqual(repair.dims(640,480),(640,480))

if __name__=="__main__":
    unittest.main()
