import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.tools.single_instance import SingleInstanceLock


class TestSingleInstanceLock(unittest.TestCase):
    def test_duplicate_acquire_is_rejected(self):
        name = f"ChessHelper.UnitTest.{os.getpid()}.{uuid.uuid4().hex[:8]}"
        first = SingleInstanceLock(name)
        second = SingleInstanceLock(name)
        self.assertTrue(first.acquire())
        try:
            self.assertTrue(first.acquire())   # 同一实例重复获取保持成功
            self.assertFalse(second.acquire())  # 另一个实例被拒绝
        finally:
            first.release()
        try:
            # 第一个释放后，第二个可以接管
            self.assertTrue(second.acquire())
        finally:
            second.release()

    def test_acquire_release_cycle(self):
        name = f"ChessHelper.UnitTest.{os.getpid()}.{uuid.uuid4().hex[:8]}"
        lock = SingleInstanceLock(name)
        self.assertFalse(lock.is_acquired)
        self.assertTrue(lock.acquire())
        self.assertTrue(lock.is_acquired)
        lock.release()
        self.assertFalse(lock.is_acquired)
        # 释放后可再次获取
        self.assertTrue(lock.acquire())
        lock.release()


if __name__ == "__main__":
    unittest.main()
