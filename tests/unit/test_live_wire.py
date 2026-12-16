"""The Beehave Action Status wire format: frames, encoder, decoder (RT8)."""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

import beehave
from beehave.live import (
    HASH_BYTES,
    REORDER_WINDOW,
    REQUEST,
    Decoder,
    Delta,
    Encoder,
    Frame,
    FrameError,
    GraphMismatchError,
    Hello,
    Request,
    State,
    WireError,
    decode_frames,
    encode_frame,
)
from tests.conftest import EXAMPLES

DRONE = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml").graph  # 10 actions
MOBILE = beehave.analyze(EXAMPLES / "mobile" / "navigate_to_goal.xml").graph  # 11 actions
DIGEST = bytes.fromhex(beehave.graph_hash(DRONE)[7:23])


def run(action: str, status: str = "running", **extra: Any) -> dict[str, Any]:
    return {"action": action, "status": status, **extra}


# ----------------------------------------------------------------- frames ---


def test_hello_is_twelve_bytes_and_carries_the_start_of_the_graph_hash() -> None:
    frame = Encoder(DRONE, session=7).hello()

    assert frame == bytes([0xB0, 1, 7]) + DIGEST + bytes([10])
    assert len(frame) == 12
    assert decode_frames(frame) == [Hello(DIGEST, 10, session=7, version=1)]
    assert beehave.graph_hash(DRONE).startswith("sha256:" + DIGEST.hex())


def test_a_delta_is_three_bytes() -> None:
    encoder = Encoder(DRONE)

    # a4 running: index 4, code 1 -> 4 << 2 | 1 = 0x11
    assert encoder.encode(run("a4")) == bytes([0xB1, 0x00, 0x11])
    # a4 failure: code 3, and the sequence number went up
    assert encoder.encode(run("a4", "failure")) == bytes([0xB1, 0x01, 0x13])
    # the tree is index 0: SUCCESS is code 2
    assert encoder.encode({"terminal": "SUCCESS"}) == bytes([0xB1, 0x02, 0x02])


def test_a_delta_with_a_time_and_a_deviation_says_so_in_its_first_byte() -> None:
    encoder = Encoder(DRONE, timestamps=True)
    encoder.encode(run("a2", t=100.0))  # the first time seen is the epoch
    deviation = {"class": "known-approximation", "reason": "no-edge"}

    frame = encoder.encode(run("a4", t=112.34, deviation=deviation))

    # 0xB0 | time | deviation | DELTA; seq 1; 123 tenths; entry; reason 1, class 1
    assert frame == bytes([0xBD, 0x01, 123, 0x11, 0x11])
    assert decode_frames(frame) == [Delta(seq=1, index=4, code=1, t=123, deviation=0x11)]


def test_a_large_index_and_a_long_time_take_more_bytes() -> None:
    frame = encode_frame(Delta(seq=9, index=40, code=2, t=3000))

    assert frame == bytes([0xB5, 9, 0xB8, 0x17, 0xA2, 0x01])
    assert decode_frames(frame) == [Delta(9, 40, 2, 3000)]


def test_state_lists_everything_that_is_not_idle() -> None:
    encoder = Encoder(DRONE)
    for event in (run("a2"), run("a2", "success"), run("a3")):
        encoder.encode(event)

    frame = encoder.state()

    # seq 2; last finished a2 success (0x0a); 2 entries: a2 success, a3 running
    assert frame == bytes([0xB2, 0x02, 0x0A, 0x02, 0x0A, 0x0D])
    assert decode_frames(frame) == [State(2, ((2, 2), (3, 1)), last=(2, 2))]


def test_state_before_anything_happened_is_four_bytes() -> None:
    assert Encoder(DRONE).state() == bytes([0xB2, 0xFF, 0x00, 0x00])


def test_sync_is_hello_then_state() -> None:
    encoder = Encoder(DRONE)

    assert encoder.sync() == encoder.hello() + encoder.state()
    assert [type(frame) for frame in decode_frames(encoder.sync())] == [Hello, State]


def test_request_is_one_byte() -> None:
    assert REQUEST == b"\xb3"
    assert encode_frame(Request()) == REQUEST
    assert decode_frames(REQUEST) == [Request()]


@pytest.mark.parametrize(
    "frame",
    [
        Hello(b"short", 3),
        Hello(DIGEST, 3, session=256),
        Hello(DIGEST, 3, version=2),
        Hello(DIGEST, -1),
        Delta(256, 1, 1),
        Delta(0, 1, 4),
        Delta(0, -1, 1),
        Delta(0, 1, 1, deviation=0),
        Delta(0, 1, 1, t=-1),
        State(0, ((2, 1), (1, 1))),
        State(0, ((1, 0),)),
        State(0, (), last=(0, 2)),
        State(0, (), last=(1, 1)),
    ],
)
def test_a_frame_with_a_field_out_of_range_is_not_written(frame: Frame) -> None:
    with pytest.raises(ValueError, match=r".+"):
        encode_frame(frame)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x00", "byte 0: 0x00 does not start a BAS frame"),
        (b"\xb1", "the frame is cut short"),
        (b"\xb1\x00", "the frame is cut short"),
        (b"\xb0\x02\x00" + DIGEST + b"\x0a", "protocol version 2, not 1"),
        (b"\xb0\x01\x00" + DIGEST[:4], "the frame is cut short"),
        (b"\xb4\x01\x00" + DIGEST + b"\x0a", "HELLO has no flags"),
        (b"\xb7", "REQUEST has no flags"),
        (b"\xb1\x00\x80\x00", "a number is not in its shortest form"),
        (b"\xb1\x00\xff\xff\xff\xff\x7f", "a number is too large"),
        (b"\xb9\x00\x05\x00", "a deviation byte is not 0"),
        (b"\xba\x00\x00\x00", "STATE has no deviation flag"),
        (b"\xb2\x00\x05\x00", "the last finished entry is not an action"),
        (b"\xb2\x00\x00\x05", "STATE is cut short"),
        (b"\xb2\x00\x00\x01\x04", "STATE lists an idle entry"),
        (b"\xb2\x00\x00\x02\x09\x05", "STATE entries are out of order"),
        (b"\xb3\x00", "byte 1: 0x00 does not start a BAS frame"),
    ],
)
def test_bytes_that_are_not_frames_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(FrameError, match=message):
        decode_frames(data)


def test_no_bytes_are_no_frames() -> None:
    assert decode_frames(b"") == []


_ENTRY = st.tuples(st.integers(0, 5000), st.integers(0, 3))
_TIME = st.none() | st.integers(0, 2**32 - 1)
_FRAMES: st.SearchStrategy[Frame] = st.one_of(
    st.builds(
        Hello,
        st.binary(min_size=HASH_BYTES, max_size=HASH_BYTES),
        st.integers(0, 5000),
        st.integers(0, 255),
    ),
    st.builds(
        Delta,
        st.integers(0, 255),
        st.integers(0, 2**26 - 1),
        st.integers(0, 3),
        _TIME,
        st.none() | st.integers(1, 255),
    ),
    st.builds(
        State,
        st.integers(0, 255),
        st.dictionaries(st.integers(0, 5000), st.integers(1, 3), max_size=20).map(
            lambda entries: tuple(sorted(entries.items()))
        ),
        st.none() | st.tuples(st.integers(1, 5000), st.integers(2, 3)),
        _TIME,
    ),
    st.just(Request()),
)


@settings(max_examples=500, deadline=None)
@given(frames=st.lists(_FRAMES, max_size=6))
def test_frames_survive_the_round_trip_alone_and_back_to_back(frames: list[Frame]) -> None:
    data = b"".join(encode_frame(frame) for frame in frames)

    assert decode_frames(data) == frames
    # One encoding per frame: what was read is written back byte for byte.
    assert b"".join(encode_frame(frame) for frame in decode_frames(data)) == data


@settings(max_examples=2000, deadline=None)
@given(data=st.binary(max_size=40))
@example(b"\xb2\x00\x00\xff\xff\xff\x7f")
@example(b"\xb1\x00" + b"\x80" * 30)
def test_the_decoder_raises_nothing_but_its_own_error_on_any_bytes(data: bytes) -> None:
    try:
        frames = decode_frames(data)
    except FrameError:
        return
    assert b"".join(encode_frame(frame) for frame in frames) == data


@settings(max_examples=1000, deadline=None)
@given(
    chunks=st.lists(
        st.one_of(
            st.binary(max_size=12),
            st.just(Encoder(DRONE).sync()),
            st.builds(lambda a, b: bytes([0xB1, a, b]), st.integers(0, 255), st.integers(0, 255)),
            st.builds(
                lambda a, b: bytes([0xB2, a, 0, 1, b]), st.integers(0, 255), st.integers(0, 255)
            ),
        ),
        max_size=12,
    )
)
def test_a_receiver_fed_anything_raises_only_wire_errors_and_stays_usable(
    chunks: list[bytes],
) -> None:
    decoder = Decoder(DRONE)

    for chunk in chunks:
        try:
            events = decoder.feed(chunk)
        except WireError:
            continue
        for event in events:
            assert set(event) <= {"action", "status", "terminal", "skipped", "t", "deviation"}
    assert set(decoder.statuses) == {vertex.id for vertex in DRONE.actions}
    assert decoder.feed(Encoder(DRONE, session=1).sync()) is not None
    assert not decoder.needs_sync


# ------------------------------------------------------- encoder, decoder ---


def linked(graph: beehave.ActionGraph = DRONE, **options: Any) -> tuple[Encoder, Decoder]:
    encoder, decoder = Encoder(graph, **options), Decoder(graph)
    assert decoder.feed(encoder.sync()) == []
    return encoder, decoder


def test_events_come_out_as_they_went_in() -> None:
    encoder, decoder = linked()
    events = [
        run("a2"),
        run("a2", "success"),
        run("a3"),
        run("a3", "idle"),
        run("a1", deviation={"class": "known-approximation", "reason": "halted"}),
        run("a1", "success"),
        {"terminal": "SUCCESS"},
    ]

    assert [e for event in events for e in decoder.feed(encoder.encode(event))] == events
    assert decoder.statuses["a1"] == "success"
    assert decoder.terminal == "SUCCESS"
    assert decoder.last_finished == ("a1", "success")
    assert not decoder.stale


def test_extra_keys_of_an_event_are_not_sent() -> None:
    encoder, decoder = linked()

    frame = encoder.encode(run("a2", seq=41, path="mission/Arm", t=3.0))

    assert len(frame) == 3
    assert decoder.feed(frame) == [run("a2")]


def test_times_are_sent_in_tenths_of_a_second_since_the_first() -> None:
    encoder, decoder = linked(timestamps=True)

    decoder.feed(encoder.encode(run("a2", t=50.0)))
    (event,) = decoder.feed(encoder.encode(run("a2", "success", t=52.26)))

    assert event == run("a2", "success", t=2.3)
    assert decoder.time == 2.3
    assert decoder.feed(encoder.state(t=60.0)) == []
    assert decoder.time == 10.0
    late = Decoder(DRONE)
    assert late.feed(encoder.hello() + encoder.state(t=61.0)) == [run("a2", "success", t=11.0)]


def test_an_event_that_changes_nothing_is_not_sent() -> None:
    encoder, _ = linked()

    assert encoder.encode({"terminal": None}) == b""
    assert encoder.encode(run("a2", "idle")) == b""
    assert encoder.encode(run("a2")) != b""
    assert encoder.encode(run("a2")) == b""


def test_a_new_run_is_one_frame_and_clears_every_action_on_the_ground() -> None:
    encoder, decoder = linked()
    for event in (run("a2", "success"), run("a3", "failure"), {"terminal": "FAILURE"}):
        decoder.feed(encoder.encode(event))

    # The tracker says: no terminal, then each action idle. One frame carries it all.
    frames = [encoder.encode(e) for e in ({"terminal": None}, run("a2", "idle"), run("a3", "idle"))]

    assert frames == [bytes([0xB1, 0x03, 0x00]), b"", b""]
    assert decoder.feed(frames[0]) == [{"terminal": None}, run("a2", "idle"), run("a3", "idle")]
    assert decoder.last_finished is None
    assert encoder.state() == bytes([0xB2, 0x03, 0x00, 0x00])


def test_a_skipped_tree_travels_as_its_own_code() -> None:
    encoder, decoder = linked()

    frame = encoder.encode({"terminal": None, "skipped": True})

    assert frame == bytes([0xB1, 0x00, 0x01])
    assert decoder.feed(frame) == [{"terminal": None, "skipped": True}]
    assert decoder.terminal is None
    assert decoder.feed(encoder.encode({"terminal": None})) == [{"terminal": None}]


@pytest.mark.parametrize(
    "event",
    [
        run("a99"),
        run("a2", "halted"),
        {"terminal": "DONE"},
        {"status": "running"},
        run("a2", deviation={"class": "odd", "reason": "no-edge"}),
        run("a2", deviation={"class": "unexplained", "reason": "odd"}),
    ],
)
def test_an_event_the_format_cannot_carry_is_refused_and_changes_nothing(
    event: dict[str, Any],
) -> None:
    encoder = Encoder(DRONE)

    with pytest.raises(ValueError, match=r".+"):
        encoder.encode(event)

    assert encoder.state() == bytes([0xB2, 0xFF, 0x00, 0x00])


def test_a_status_event_object_is_encoded_like_its_dict() -> None:
    result = beehave.analyze(EXAMPLES / "aerial" / "drone_mission.xml")
    tracker = beehave.live.Tracker(result.graph, result.tree)
    (event,) = tracker.feed(6, "RUNNING")

    assert Encoder(DRONE).encode(event) == Encoder(DRONE).encode(event.to_dict())


# -------------------------------------------------------- the graph check ---


def test_a_hello_for_another_graph_is_refused_and_frames_are_ignored() -> None:
    decoder = Decoder(DRONE)
    other = Encoder(MOBILE)

    with pytest.raises(GraphMismatchError, match=r"the sender follows graph [0-9a-f]{16} \(11"):
        decoder.feed(other.sync())

    assert not decoder.matched
    assert decoder.needs_sync
    assert decoder.feed(other.encode(run("a2"))) == []
    assert decoder.statuses["a2"] == "idle"
    assert decoder.dropped == 1


def test_frames_before_a_hello_are_ignored() -> None:
    encoder, decoder = Encoder(DRONE), Decoder(DRONE)

    assert decoder.feed(encoder.encode(run("a2")) + encoder.state()) == []
    assert decoder.dropped == 2
    assert decoder.feed(encoder.sync()) == [run("a2")]


def test_an_action_the_graph_does_not_have_is_a_frame_error_and_nothing_is_applied() -> None:
    encoder, decoder = linked()
    good = encoder.encode(run("a2"))

    with pytest.raises(FrameError, match="action 11, but the graph has 10 actions"):
        decoder.feed(good + encode_frame(Delta(1, 11, 1)))
    with pytest.raises(FrameError, match="action 12"):
        decoder.feed(encode_frame(State(0, ((12, 1),))))
    with pytest.raises(FrameError, match="action 13"):
        decoder.feed(encode_frame(State(0, (), last=(13, 2))))

    assert decoder.statuses["a2"] == "idle"


def test_a_request_is_nothing_to_a_receiver() -> None:
    _, decoder = linked()

    assert decoder.feed(REQUEST) == []
    assert decoder.dropped == 0


# ------------------------------------------------------------ a lossy link ---


def test_a_receiver_that_joins_late_is_exact_after_one_state_frame() -> None:
    encoder = Encoder(DRONE)
    for event in (run("a2", "success"), run("a3", "success"), run("a4")):
        encoder.encode(event)
    decoder = Decoder(DRONE)

    events = decoder.feed(encoder.sync())

    assert events == [run("a2", "success"), run("a3", "success"), run("a4")]
    assert decoder.last_finished == ("a3", "success")
    assert not decoder.needs_sync


def test_a_delta_before_any_state_is_applied_but_the_picture_stays_stale() -> None:
    encoder, decoder = Encoder(DRONE), Decoder(DRONE)
    decoder.feed(encoder.hello())

    assert decoder.feed(encoder.encode(run("a2"))) == [run("a2")]
    assert decoder.stale
    assert decoder.needs_sync


def test_a_lost_frame_is_seen_as_a_gap_and_state_repairs_it() -> None:
    encoder, decoder = linked()
    decoder.feed(encoder.encode(run("a2")))
    encoder.encode(run("a2", "success"))  # lost
    encoder.encode(run("a3"))  # lost

    events = decoder.feed(encoder.encode(run("a3", "success")))

    assert events == [run("a3", "success")]
    assert decoder.stale
    assert decoder.lost == 2
    assert decoder.statuses["a2"] == "running"  # stale: the success never arrived
    assert decoder.feed(encoder.state()) == [run("a2", "success")]
    assert not decoder.stale


def test_a_state_frame_brings_a_terminal_and_takes_one_away() -> None:
    encoder, decoder = linked()
    encoder.encode(run("a2", "success"))
    encoder.encode({"terminal": "SUCCESS"})

    assert decoder.feed(encoder.state()) == [run("a2", "success"), {"terminal": "SUCCESS"}]

    encoder.encode({"terminal": None})
    encoder.encode(run("a2"))

    assert decoder.feed(encoder.state()) == [{"terminal": None}, run("a2")]


def test_a_repeated_frame_is_dropped() -> None:
    encoder, decoder = linked()
    frame = encoder.encode(run("a2"))

    assert decoder.feed(frame) == [run("a2")]
    assert decoder.feed(frame) == []
    assert decoder.dropped == 1
    assert not decoder.stale


def test_a_late_frame_is_dropped_so_it_cannot_undo_a_newer_one() -> None:
    encoder, decoder = linked()
    running = encoder.encode(run("a2"))
    success = encoder.encode(run("a2", "success"))

    assert decoder.feed(success) == [run("a2", "success")]
    assert decoder.feed(running) == []

    assert decoder.statuses["a2"] == "success"
    assert (decoder.lost, decoder.dropped, decoder.stale) == (1, 1, True)


def test_a_state_frame_older_than_what_was_applied_is_dropped() -> None:
    encoder, decoder = linked()
    old_state = encoder.state()
    decoder.feed(encoder.encode(run("a2")))

    assert decoder.feed(old_state) == []
    assert decoder.statuses["a2"] == "running"
    assert decoder.feed(encoder.state()) == []  # the current one changes nothing


def test_the_sequence_number_wraps() -> None:
    encoder, decoder = linked()

    for _ in range(300):
        decoder.feed(encoder.encode(run("a2")))
        decoder.feed(encoder.encode(run("a2", "success")))

    assert (decoder.lost, decoder.dropped, decoder.stale) == (0, 0, False)


def test_a_sender_that_restarts_announces_a_new_session() -> None:
    encoder, decoder = linked(session=1)
    for _ in range(5):
        decoder.feed(encoder.encode(run("a2")))
        decoder.feed(encoder.encode(run("a2", "success")))
    restarted = Encoder(DRONE, session=2)

    # Without the new session, sequence number 0 would look like a late frame.
    events = decoder.feed(restarted.sync())

    assert events == [run("a2", "idle")]
    assert decoder.session == 2
    assert decoder.feed(restarted.encode(run("a3"))) == [run("a3")]
    assert (decoder.lost, decoder.stale) == (0, False)


def test_the_same_hello_again_changes_nothing() -> None:
    encoder, decoder = linked()
    decoder.feed(encoder.encode(run("a2")))

    assert decoder.feed(encoder.hello()) == []
    assert not decoder.stale


def test_an_unknown_deviation_code_from_a_newer_sender_is_kept_as_unknown() -> None:
    _, decoder = linked()

    (event,) = decoder.feed(encode_frame(Delta(0, 2, 1, deviation=0xFF)))

    assert event["deviation"] == {"class": "unknown", "reason": "unknown"}


_STEP = st.tuples(st.integers(0, 10), st.integers(0, 3))


@settings(max_examples=300, deadline=None)
@given(
    steps=st.lists(_STEP, max_size=60),
    fate=st.lists(st.sampled_from(["ok", "ok", "ok", "lost", "twice", "late"]), max_size=60),
    sync_every=st.integers(1, 20),
)
def test_whatever_the_link_does_the_next_state_frame_makes_the_receiver_exact(
    steps: list[tuple[int, int]], fate: list[str], sync_every: int
) -> None:
    encoder, decoder = Encoder(DRONE), Decoder(DRONE)
    decoder.feed(encoder.hello())
    held: list[bytes] = []
    for number, (index, code) in enumerate(steps):
        if index == 0:
            event: dict[str, Any] = {"terminal": [None, None, "SUCCESS", "FAILURE"][code]}
            if code == 1:
                event["skipped"] = True
        else:
            event = run(f"a{index}", ["idle", "running", "success", "failure"][code])
        frame = encoder.encode(event)
        what = fate[number] if number < len(fate) else "ok"
        if what == "late":
            held.append(frame)
            continue
        if what != "lost":
            decoder.feed(frame * (2 if what == "twice" else 1))
        if held and len(held) < REORDER_WINDOW:
            decoder.feed(held.pop(0))
        if number % sync_every == 0:
            decoder.feed(encoder.state())
            if not held:
                assert decoder.feed(encoder.state()) == []
                assert not decoder.stale

    decoder.feed(encoder.sync())

    twin = Decoder(DRONE)
    twin.feed(encoder.sync())
    assert decoder.statuses == twin.statuses
    assert decoder.terminal == twin.terminal
    assert decoder.last_finished == twin.last_finished
    assert not decoder.needs_sync
