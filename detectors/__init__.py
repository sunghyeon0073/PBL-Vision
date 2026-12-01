"""감지 기능 모음 — 기능 하나당 파일 하나"""
from detectors.env import EnvDetector
from detectors.ppe import PPEDetector

__all__ = ["PPEDetector", "EnvDetector"]
