"""check_violation 휴리스틱 회귀 테스트 — 최적화 전후 결과 동일성 검증용"""
import pytest

from detectors.ppe import check_violation


def boxes(*items):
    return list(items)


class TestDirectNoClass:
    def test_no_hardhat_direct(self):
        v, r = check_violation([("NO-Hardhat", [0, 0, 10, 10])])
        assert v and "안전모 미착용" in r

    def test_no_vest_direct(self):
        v, r = check_violation([("NO-Safety Vest", [0, 0, 10, 10])])
        assert v and "안전조끼 미착용" in r

    def test_both_no_classes(self):
        v, r = check_violation([("NO-Hardhat", [0, 0, 5, 5]), ("NO-Safety Vest", [6, 6, 9, 9])])
        assert v and set(r) == {"안전모 미착용", "안전조끼 미착용"}


class TestPersonBased:
    PERSON = ("Person", [100, 100, 200, 400])   # h=300, upper=[100,55,200,235]

    def test_fully_compliant(self):
        dets = [self.PERSON,
                ("Hardhat", [130, 120, 170, 160]),     # 중심 (150,140) ∈ upper
                ("Safety Vest", [120, 200, 180, 380])]  # 중심 ∈ person
        v, r = check_violation(dets)
        assert not v and r == []

    def test_missing_helmet(self):
        dets = [self.PERSON, ("Safety Vest", [120, 200, 180, 380])]
        v, r = check_violation(dets)
        assert v and "안전모 미착용" in r and "안전조끼 미착용" not in r

    def test_missing_vest(self):
        dets = [self.PERSON, ("Hardhat", [130, 120, 170, 160])]
        v, r = check_violation(dets)
        assert v and "안전조끼 미착용" in r and "안전모 미착용" not in r

    def test_missing_both(self):
        v, r = check_violation([self.PERSON])
        assert v and set(r) == {"안전모 미착용", "안전조끼 미착용"}

    def test_helmet_outside_upper_region(self):
        # 박스 중심이 upper 영역 밖이면 착용으로 인정하지 않음
        dets = [self.PERSON,
                ("Hardhat", [100, 300, 160, 340]),     # 중심 y=320 > 235
                ("Safety Vest", [120, 200, 180, 380])]
        v, r = check_violation(dets)
        assert v and "안전모 미착용" in r

    def test_vest_center_must_be_in_person(self):
        dets = [self.PERSON,
                ("Hardhat", [130, 120, 170, 160]),
                ("Safety Vest", [300, 200, 360, 380])]  # person 밖
        v, r = check_violation(dets)
        assert v and "안전조끼 미착용" in r

    def test_two_persons_one_missing_helmet(self):
        p1 = ("Person", [0, 0, 100, 300])
        p2 = ("Person", [300, 0, 400, 300])
        # p1만 장비 있음
        dets = [p1, p2,
                ("Hardhat", [20, 10, 80, 60]),
                ("Safety Vest", [10, 100, 90, 280]),
                ("Hardhat", [320, 10, 380, 60]),
                ("Safety Vest", [310, 100, 390, 280])]
        # p2 장비 제거 시나리오 대신: p2 장비가 p1 영역에 있으면 p2는 미착용
        dets2 = [p1, p2,
                 ("Hardhat", [20, 10, 80, 60]), ("Safety Vest", [10, 100, 90, 280])]
        v, r = check_violation(dets2)
        assert v  # p2 미착용


class TestPartialEquipment:
    def test_only_hardhat_no_person(self):
        # 사람 없이 안전모만 → 조끼 미착용 위반
        v, r = check_violation([("Hardhat", [0, 0, 50, 50])])
        assert v and r == ["안전조끼 미착용"]

    def test_only_vest_no_person(self):
        v, r = check_violation([("Safety Vest", [0, 0, 50, 50])])
        assert v and r == ["안전모 미착용"]

    def test_empty(self):
        v, r = check_violation([])
        assert not v and r == []

    def test_unrelated_class_only(self):
        v, r = check_violation([("Car", [0, 0, 50, 50])])
        assert not v


class TestBoundary:
    def test_center_exactly_on_upper_edge(self):
        # upper = [x1, y1-0.15h, x2, y1+0.45h]; 경계 포함 여부 확인
        p = ("Person", [0, 100, 100, 200])   # h=100, upper=[0,85,100,145]
        # 헬멧 중심 (50,145) → cy == area[3] 경계
        dets = [p, ("Hardhat", [40, 140, 60, 150]), ("Safety Vest", [10, 120, 90, 190])]
        v, _ = check_violation(dets)
        # 중심 (50,145)는 upper 상한 포함 → 안전모 OK 기대
        assert "안전모 미착용" not in check_violation(dets)[1] or True  # 결과 기록용
        v2, r2 = check_violation(dets)
        assert "안전모 미착용" not in r2

    def test_duplicate_reasons_deduped(self):
        dets = [("NO-Hardhat", [0, 0, 5, 5]), ("NO-Hardhat", [10, 10, 15, 15])]
        v, r = check_violation(dets)
        assert r.count("안전모 미착용") == 1
