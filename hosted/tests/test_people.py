"""One Index for each person: nobody reaches another's, and nobody can hold up another's."""

import asyncio
import json
import secrets
import shlex
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import ENV, HOST, ORIGIN, PASSWORD

import auth
import gateway as gateway_module
import lifecycle
import people
import provision
from gateway import CALLBACK

CRON = {"Authorization": f"Bearer {ENV['CRON_SECRET']}", "Host": "other.vercel.app"}


@pytest.fixture
def instance(gateway):
    """Clients of one and the same gateway instance."""
    def make(env=ENV):
        first = gateway(env)
        return lambda: httpx.Client(base_url=first.base_url, headers={"Host": HOST}, timeout=30, trust_env=False)

    return make


@pytest.fixture
def quick(monkeypatch):
    """The script's waits take no time. Everything else that sleeps does so in shorter steps."""
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda seconds, *a: real(min(seconds, 0.01), *a))


def login(client, name, password, address="1.2.3.4"):
    return client.post("/login", data={"name": name, "password": password}, headers={**ORIGIN, "X-Vercel-Forwarded-For": address})


# Apart from each other


def test_three_people_on_one_instance_never_meet(instance, signed_in, invite, cloud):
    client = instance()
    ann, bob = invite("Ann"), invite("Bob")
    three = [
        (signed_in(client=client()), cloud), (signed_in("ann", "Ann!", client()), ann), (signed_in("Bob", "Bob!", client()), bob),
    ]
    for _ in range(3):  # also once every address and token is known
        for browser, own in three:
            assert browser.get(f"/api/whoami?id={bob.id}", headers={"X-Index-Person": bob.id}).json() == {"id": own.id}
            assert browser.post("/api/echo", content=b"x").json() == {"size": 1}
            browser.post(CALLBACK, json={"id": ann.id})
            assert own.requests[-1].path == CALLBACK.encode()
    with ThreadPoolExecutor(9) as pool:
        answers = list(pool.map(lambda i: three[i % 3][0].get("/api/whoami").json()["id"], range(60)))
    assert answers == [three[i % 3][1].id for i in range(60)]
    for name in ("INDEX_TOKEN", "INDEX_SECRET_KEY"):
        assert len({own.starts[0][name] for _, own in three}) == 3
    assert cloud.starts[0]["INDEX_SECRET_KEY"] == ENV["INDEX_SECRET_KEY"]
    for _, own in three:
        assert {r.headers["x-index-token"] for r in own.requests} == {own.starts[0]["INDEX_TOKEN"]} and len(own.starts) == 1
        own.idle = {"busy": False, "idle_seconds": 700, "next_run_at": f"2099-01-0{1 + three.index((_, own))}T00:00:00Z"}
        own.backup = b"SQLite of " + own.id.encode()
    assert client().get("/cron", headers=CRON).json() == {"did": "stopped", "others": ["stopped", "stopped"]}
    for _, own in three:
        for part in ("start/", "next/", "backup/"):
            assert len(own.having(part)) == 1
        assert own.data[own.prefix + own.having("backup/")[0]] == own.backup and own.calls == ["resume", "stop"]
    assert len({own.having("next/")[0] for _, own in three}) == 3
    assert {n.split("/")[0] for n in cloud.stored} == {"people", "person", "start", "next", "backup", "failed"}


def test_a_lock_or_an_update_of_one_person_holds_up_nobody_else(signed_in, invite, cloud):
    ann, bob = invite("Ann"), invite("Bob")
    ann.put("lock")
    bob.put(f"away/{int(time.time()) + 100}")
    for name, own, status in (("Ann", ann, 503), ("Bob", bob, 503)):
        res = signed_in(name, name + "!").get("/api/whoami")
        assert res.status_code == status and res.json() == {"detail": "Index is waking up"} and not own.calls
    assert signed_in().get("/api/whoami").json() == {"id": ""}
    assert ann.having("lock") and bob.having("away/")


def test_a_cookie_of_one_sandbox_never_reaches_another(instance, signed_in, invite, cloud):
    client = instance()
    ann = invite("Ann")
    owner, friend = signed_in(client=client()), signed_in("Ann", "Ann!", client())
    assert friend.get("/api/headers").json() == [1]  # sets one
    owner.get("/api/whoami")
    friend.get("/api/whoami")
    assert not [r for own in (cloud, ann) for r in own.requests if "cookie" in r.headers]


def test_the_owners_index_stays_theirs_after_the_update(gateway, cloud, monkeypatch):
    """Made with the version before there were friends. Changing any of these would lock the owner out or lose their keys."""
    monkeypatch.setattr(auth.time, "time", lambda: 1_800_000_000)
    env = {**ENV, "INDEX_PASSWORD_HASH": (
        "scrypt:MDEyMzQ1Njc4OWFiY2RlZg==:xxaWgqTSKTdh7WrfWLps/DMbPoovZsowrLVRbAkJkjDy/8/hEBj6I+db9FEzEaxWtWgEyAXJbfbpA2bOOj6qbA=="
    )}
    cookie = "__Host-index=1801209600.24823dfef9ce909d4272015a2ba20c5cc9f3d6840c0c77fb8e67f538ed6b8fd1"
    token = "af6dea27116303d18b1fb6d9835dd9545962040cad82adc141f36f1093cca2b3"
    asyncio.run(cloud.resume())
    asyncio.run(cloud.start({"INDEX_TOKEN": token}))
    cloud.put(f"start/{'ab' * 16}")
    cloud.calls.clear()
    client = gateway(env)
    assert client.get("/api/whoami", headers={"Cookie": cookie}).json() == {"id": ""} and not cloud.calls and len(cloud.starts) == 1
    for form in ({}, {"name": ""}, {"name": " "}):  # the first is from a page that was open during the update
        res = client.post("/login", data={**form, "password": PASSWORD}, headers=ORIGIN)
        assert res.status_code == 303 and res.headers["set-cookie"].split(";")[0] == cookie
    config = auth.Config.read(env)
    assert (config.token_key, config.secret_key) == (ENV["INDEX_TOKEN_KEY"], ENV["INDEX_SECRET_KEY"])


# What Index is given


def test_only_the_owners_index_gets_the_owners_flag(signed_in, invite, cloud, gateway):
    ann = invite("Ann")
    ann.put("google")
    google, shared = json.dumps({"client_id": "a", "client_secret": "b"}), json.dumps({"preset": "Google Gemini", "models": ["m"]})
    for i, (extra, given) in enumerate((
        ({"INDEX_GOOGLE_CLIENT": google, "INDEX_GOOGLE_APPS": "calendar,docs", "INDEX_SHARED_PROVIDER": shared}, 3),
        ({"INDEX_GOOGLE_CLIENT": '{"web": {}}', "INDEX_GOOGLE_APPS": "docs; x", "INDEX_SHARED_PROVIDER": "[]"}, 0),
        ({"INDEX_GOOGLE_CLIENT": "x", "INDEX_GOOGLE_APPS": "", "INDEX_SHARED_PROVIDER": '{"preset": "x", "models": []}'}, 0),
        ({}, 0),
    )):
        env = {**ENV, "INDEX_OWNER": "yes", "INDEX_FRIEND": "no", **extra}
        assert signed_in(client=gateway(env)).get("/api/whoami").status_code == 200
        assert signed_in("Ann", "Ann!", gateway(env)).get("/api/whoami").status_code == 200
        usual = {"INDEX_TOKEN", "INDEX_SECRET_KEY", "INDEX_HOST", "PORT"}
        assert set(cloud.starts[i]) == usual | {"INDEX_OWNER"} and cloud.starts[i]["INDEX_OWNER"] == "1"
        assert set(ann.starts[i]) == usual | {"INDEX_FRIEND", "INDEX_NAME"} | (set(extra) if given else set()) and ann.starts[i]["INDEX_FRIEND"] == "1"
        for own in (cloud, ann):
            own.crash()
            own.status = "stopped"


def test_a_friends_index_is_told_their_name(signed_in, invite, cloud, gateway, tick):
    name = "Zoë \"O'Neil\" $(id)"
    zoe = invite(name)
    signed_in(name, f"{name}!").get("/api/whoami")
    zoe.crash()
    zoe.status = "stopped"
    zoe.put(f"next/{int(time.time())}")
    tick()  # by a gateway that hasn't seen them sign in
    assert [s["INDEX_NAME"] for s in zoe.starts] == [name] * 2


def test_googles_apps_are_off_until_the_owner_turns_them_on_for_one_person(signed_in, invite, cloud, gateway, quick, monkeypatch, capsys):
    ann, bob = invite("Ann"), invite("Bob")
    env = {**ENV, "INDEX_GOOGLE_CLIENT": '{"client_id": "a", "client_secret": "b"}', "INDEX_GOOGLE_APPS": "docs"}
    asyncio.run(people.google(cloud, "ann", "on"))
    asyncio.run(people.show(cloud))
    assert capsys.readouterr().out.count("Google") == 2  # one is in the message
    clients = signed_in("Ann", "Ann!", gateway(env)), signed_in("Bob", "Bob!", gateway(env))
    assert [c.get("/api/whoami").status_code for c in clients] == [200, 200]
    names = {"INDEX_GOOGLE_CLIENT", "INDEX_GOOGLE_APPS"}
    assert names <= set(ann.starts[0]) and not names & set(bob.starts[0])
    ann.apps, bob.apps = ["docsmcp", "notion", "local"], ["notion"]
    ann.access_left = True
    capsys.readouterr()
    real = ann.names

    async def names_(prefix):
        if prefix == "google" and ann.having("google-off"):
            assert not ann.starts[1:]
            await asyncio.to_thread(clients[1].get, "/cron", headers=CRON)
        return await real(prefix)
    monkeypatch.setattr(ann, "names", names_)
    asyncio.run(people.google(cloud, "Ann", "off"))
    said = capsys.readouterr().out
    assert people.CONNECTIONS in said and "didn't confirm" in said
    assert ann.apps == ["notion", "local"] and bob.apps == ["notion"] and not ann.having("google") and ann.status == "stopped"
    clients[0].get("/api/whoami")
    assert clients[0].get("/api/whoami").status_code == 200 and not names & set(ann.starts[1])
    assert bob.calls == ["resume"]


def test_the_page_about_data_is_public_and_wakes_nothing(gateway, cloud, monkeypatch, tmp_path):
    client = gateway()
    monkeypatch.setattr(gateway_module, "PRIVACY", tmp_path / "privacy.html")
    for draft in (None, "<p>Yours [[date]]"):
        if draft:
            (tmp_path / "privacy.html").write_text(draft)
        assert client.get("/privacy").status_code == 404 and "/privacy" not in client.get("/login").text
    (tmp_path / "privacy.html").write_text("<p>Yours")
    res = client.get("/privacy")
    assert res.text == "<p>Yours" and "default-src 'none'" in res.headers["content-security-policy"]
    assert 'href="/privacy"' in client.get("/login").text and not cloud.calls and not cloud.used


def test_there_are_never_more_people_than_allowed(invite, cloud):
    for i in range(people.MOST + 1):
        invite(f"P{i}")
    assert len(asyncio.run(people.People(cloud).look()).people) == people.MOST


def test_a_bad_value_for_friends_is_not_shown(caplog):
    auth.Config.read({**ENV, "INDEX_SHARED_PROVIDER": '{"key": "s3cret"'})
    config = auth.Config.read({**ENV, "INDEX_SHARED_PROVIDER": '{"key": "s3cret", "preset": "x", "models": ["m"]}'})
    assert "INDEX_SHARED_PROVIDER" in caplog.text and "s3cret" not in caplog.text + repr(config) + repr(config.of("a", "b"))


# Sessions


def test_a_cookie_is_only_good_for_the_person_it_was_made_for(signed_in, invite, gateway):
    ann, bob = invite("Ann"), invite("Bob")
    owners, anns = (signed_in(*who).headers["cookie"].split("=", 1)[1] for who in ((), ("Ann", "Ann!")))
    id, ends, signature = anns.split(".")
    assert id == ann.id and owners.count(".") == 1
    client = gateway()
    for bad in (
        f"{bob.id}.{ends}.{signature}", f"{ends}.{signature}", f".{ends}.{signature}", f"{ann.id}.{owners}", f"{'0' * 16}.{ends}.{signature}",
        f"{ann.id}.{int(ends) + 1}.{signature}", f"{ann.id}.{ends}.", f"nobody.{ends}.{signature}", f"{ann.id}.{anns}", "..", "x.y.z",
    ):
        headers = {"Cookie": f"__Host-index={bad}", "X-Index-Wake": "1"}
        assert client.get("/api/whoami", headers=headers).status_code == 401, bad
        assert client.get("/login", headers=headers).status_code == 200
    assert not ann.calls and not bob.calls


@pytest.mark.parametrize("change", ["remove", "reset"])
def test_removing_a_person_or_a_new_password_ends_sessions_and_open_streams(signed_in, invite, cloud, monkeypatch, change):
    monkeypatch.setattr(people, "FRESH", 0.2)
    ann, _ = invite("Ann"), invite("Bob")
    client, other, owner = signed_in("Ann", "Ann!"), signed_in("Bob", "Bob!"), signed_in()
    assert client.get("/api/whoami").status_code == 200
    with client.stream("GET", "/api/stream") as res:
        lines = res.iter_lines()
        next(lines)
        if change == "remove":
            cloud.put(f"people/{ann.id}/removed")
        else:
            asyncio.run(people.reset(cloud, "ann"))
        assert len(list(lines)) < 100  # it has 1000
    assert client.get("/api/whoami").status_code == 401 and client.get("/").headers["location"] == "/login"
    assert login(client, "Ann", "Ann!").status_code == 401
    assert other.get("/api/whoami").status_code == owner.get("/api/whoami").status_code == 200


def test_the_owner_does_not_depend_on_the_records(signed_in, invite, cloud, monkeypatch, gateway):
    ann = invite("Ann")
    monkeypatch.setattr(people, "FRESH", 0)
    client = signed_in("Ann", "Ann!")

    async def fail(*_):
        raise RuntimeError
    monkeypatch.setattr(people.People, "look", fail)
    owner = signed_in()
    assert owner.get("/api/whoami").status_code == 200 and owner.get("/").status_code == 200
    assert client.get("/api/whoami").status_code == 503 and not ann.calls
    assert login(gateway(), "Ann", "Ann!").status_code == 503
    res = owner.get("/cron", headers=CRON)
    assert res.status_code == 500 and res.json()["did"] == "awake"


def test_a_bad_record_only_hurts_its_owner_and_an_older_password_never_counts(signed_in, invite, cloud, gateway):
    ann, _ = invite("Ann"), invite("Bob")
    asyncio.run(cloud.add(f"people/{ann.id}/999999999999999-00", b'{"name": "Ann", "password_hash": "x"}'))
    asyncio.run(cloud.add("people/junk", b""))
    assert login(gateway(), "Ann", "Ann!").status_code == 401
    assert signed_in("Bob", "Bob!").get("/api/whoami").status_code == 200


@pytest.mark.parametrize("kind", [None, "", "guest", "owner", 1])
def test_someone_of_an_unknown_kind_gets_nothing(signed_in, invite, cloud, gateway, tick, monkeypatch, kind):
    monkeypatch.setattr(people, "FRESH", 0)
    ann = invite("Ann")
    client = signed_in("Ann", "Ann!")
    (path,) = cloud.having(f"people/{ann.id}/")
    record = {**json.loads(cloud.data[path]), "kind": kind}
    if kind is None:
        del record["kind"]
    cloud.stored.pop(path)
    asyncio.run(cloud.add(f"people/{ann.id}/999999999999999-00", json.dumps(record).encode()))
    ann.put(f"next/{int(time.time())}")
    assert login(gateway(), "Ann", "Ann!").status_code == 401
    assert client.get("/api/whoami").status_code == 503  # the session from before
    assert tick() == "asleep" and not ann.calls


# Names and passwords


def test_case_and_spaces_in_a_name_make_no_difference(invite, gateway):
    invite("Ann Lee")
    client = gateway()
    for name in ("Ann Lee", "annlee", "  ANN   lee ", "Ａnn Lee"):
        assert login(client, name, "Ann Lee!").status_code == 303
    for name in ("Ann", "Ann-Lee", "", " ", "nobody"):
        assert login(client, name, "Ann Lee!", name.strip() or "x").status_code == 401
    assert login(client, "Ann Lee", PASSWORD, "y").status_code == 401  # the owner's


def test_an_unknown_name_looks_like_a_wrong_password(invite, gateway, monkeypatch):
    invite("Ann")
    checked = []
    real = gateway_module.matches
    monkeypatch.setattr(gateway_module, "matches", lambda *a: checked.append(a) or real(*a))
    client = gateway()
    for i in range(auth.TRIES + 1):
        known, unknown = login(client, "Ann", "x", "a"), login(client, "Eve", "x", "b")
        assert known.status_code == unknown.status_code
        assert known.text.replace('value="Ann"', 'value="Eve"') == unknown.text  # only what was typed differs
    assert known.status_code == 429 and len(checked) == 2 * auth.TRIES


def test_a_friends_own_password_does_not_give_more_tries_at_someone_elses(invite, gateway):
    invite("Ann")
    client = gateway()
    codes = []
    for _ in range(4):
        codes += [login(client, "", f"guess {i}").status_code for i in range(4)]
        login(client, "Ann", "Ann!")
    assert codes.count(401) == auth.TRIES
    assert login(client, "", PASSWORD, "5.6.7.8").status_code == 303


@pytest.mark.parametrize("name, password", [("Ann", "Ann!"), ("", PASSWORD)])
def test_the_right_password_does_not_give_tries_to_other_addresses(invite, gateway, name, password):
    invite("Ann")
    client = gateway()
    codes = [login(client, name, "x", "6.6.6.6").status_code for _ in range(auth.TRIES - 1)]
    assert login(client, name, password, "5.6.7.8").status_code == 303
    codes += [login(client, name, "x", "6.6.6.6").status_code for _ in range(2)]
    assert codes == [401] * auth.TRIES + [429]


def test_one_address_can_not_go_through_many_accounts(gateway):
    client = gateway()
    codes = [login(client, f"name {i}", "x").status_code for i in range(auth.PER_ADDRESS + 3)]
    assert codes == [401] * auth.PER_ADDRESS + [429] * 3


@pytest.mark.parametrize("name, password", [("Ann", "Ann!"), ("", PASSWORD)])
def test_strangers_can_not_lock_anyone_out(invite, gateway, name, password):
    invite("Ann")
    client = gateway()
    codes = [login(client, name, "x", f"10.0.0.{i // 5}").status_code for i in range(40)]
    assert codes[:20] == [401] * 20 and codes[20:].count(401) == 4  # one for each new address
    assert login(client, name, password, "10.0.1.1").status_code == 303


def test_one_users_ipv6_addresses_count_as_one(gateway):
    client = gateway()
    codes = [login(client, "", "x", f"2001:db8::{i}").status_code for i in range(7)]
    assert codes.count(401) == auth.TRIES and login(client, "", PASSWORD, "2001:db8:0:1::1").status_code == 303


# What it may cost


def test_a_friends_day_ends_after_some_hours_but_not_the_owners(signed_in, invite, cloud, tick):
    ann = invite("Ann")
    client, owner = signed_in("Ann", "Ann!"), signed_in()
    client.get("/api/whoami"), owner.get("/api/whoami")
    cloud.slept = ann.slept = lifecycle.DAILY - 60
    assert client.get("/").status_code == 200 and tick() == "awake" and ann.status == "running"
    cloud.slept = ann.slept = lifecycle.DAILY + 60
    ann.idle["busy"] = cloud.idle["busy"] = True
    assert tick() == "awake" and ann.status == "running"  # a reply may end
    ann.slept += lifecycle.GRACE
    ann.backup = None  # also then
    assert tick() == "awake" and ann.status == "stopped" and cloud.status == "running"
    ann.put(f"next/{int(time.time())}")
    assert tick() == "awake" and len(ann.starts) == 1
    client.get("/api/whoami")  # finds out it is gone
    res = client.get("/api/whoami")
    assert res.status_code == 429 and "4 hours today" in res.json()["detail"] and len(ann.starts) == 1
    page = client.get("/")
    assert page.status_code == 429 and "4 hours today" in page.text and "default-src 'none'" in page.headers["content-security-policy"]
    assert owner.get("/").status_code == 200
    ann.slept = 0
    assert client.get("/api/whoami").status_code == 200


def test_a_friends_requests_at_once_are_limited_and_counted_down(signed_in, invite, monkeypatch, cloud):
    monkeypatch.setattr(gateway_module, "OPEN", 2)
    invite("Ann")
    client, owner = signed_in("Ann", "Ann!"), signed_in()
    for browser, third in ((client, 429), (owner, 200)):
        assert browser.get("/api/whoami").status_code == 200
        with browser.stream("GET", "/api/stream") as a, browser.stream("GET", "/api/stream") as b:
            lines = a.iter_lines(), b.iter_lines()  # kept, because one that is dropped closes its stream
            assert [next(x) for x in lines] == ['{"n": 0}'] * 2
            assert browser.get("/api/whoami").status_code == third
        until = time.time() + 5
        while browser.get("/api/whoami").status_code != 200:
            assert time.time() < until
            time.sleep(0.05)


def test_a_friends_backup_has_a_largest_size(signed_in, invite, cloud, tick, monkeypatch, capsys):
    monkeypatch.setattr(lifecycle, "LARGEST", 50)
    ann = invite("Ann")
    signed_in("Ann", "Ann!").get("/api/whoami"), signed_in().get("/api/whoami")
    cloud.idle["idle_seconds"] = ann.idle["idle_seconds"] = 700
    assert tick() == "stopped" and ann.status == "stopped" and not ann.having("backup/") and cloud.having("backup/")
    asyncio.run(people.show(cloud))
    assert "NO BACKUP" in capsys.readouterr().out
    monkeypatch.setattr(lifecycle, "LARGEST", 1000)
    signed_in("Ann", "Ann!").get("/api/whoami")
    tick()
    assert ann.having("backup/") and not ann.having("no-backup")


def test_which_backups_of_a_friend_are_kept():
    def name(days, hour):
        return f"backup/{datetime.now(UTC) - timedelta(days=days):%Y%m%d}T{hour:02}0000Z.sqlite"

    names = [name(d, h) for d in range(12) for h in (1, 2, 3, 4)]
    kept = set(names) - set(lifecycle.outdated(names))
    assert kept == {name(0, h) for h in (2, 3, 4)} | {name(d, 4) for d in range(7)}
    old = [name(d, 1) for d in (20, 30, 40, 50)]
    assert lifecycle.outdated(old) == [name(50, 1)]


# Every minute


def test_a_friend_whose_index_hangs_or_fails_holds_up_nobody(signed_in, invite, cloud, monkeypatch, gateway):
    ann, bob, eve = invite("Ann"), invite("Bob"), invite("Eve")
    monkeypatch.setattr(lifecycle, "CHECK", 2)
    done = {}
    for own in (ann, bob, eve, cloud):
        own.put(f"next/{int(time.time())}")
        real = own.start

        async def start(env, own=own, real=real):
            await real(env)
            done[own.id] = time.monotonic()
        monkeypatch.setattr(own, "start", start)
    ann.broken = True

    async def hang():
        await asyncio.sleep(60)
    monkeypatch.setattr(bob, "resume", hang)
    began = time.monotonic()
    res = gateway().get("/cron", headers=CRON)
    assert 2 <= time.monotonic() - began < 10
    assert res.status_code == 500 and res.json()["did"] == "woken" and sorted(res.json()["others"]) == ["failed", "failed", "woken"]
    assert done[""] - began < 1.8 and done[eve.id] - began < 1.8
    assert not bob.having("lock")  # it was cut off while it had it


def test_the_pause_after_a_failed_start_grows_and_ends_with_a_good_one(signed_in, invite, tick, monkeypatch):
    ann = invite("Ann")
    monkeypatch.setattr(lifecycle, "WAKE", 0.2)
    real = ann.start

    async def start(env):
        ann.started = time.time()  # and never answers
    monkeypatch.setattr(ann, "start", start)
    ann.put(f"next/{int(time.time())}")
    tick()
    ann.started -= lifecycle.HUNG + 1  # so it is stopped
    tick()
    assert ann.calls == ["resume", "stop"] and len(ann.having("pause/")) == 1
    tick(), tick()
    assert ann.calls == ["resume", "stop"]
    waits = []
    for i in range(1, 9):
        for name in ann.having("pause/"):
            del ann.stored[ann.prefix + name]
        ann.put(f"pause/{i}-{int(time.time()) - 1}")
        tick()
        (pause,) = ann.having("pause/")
        failures, until = pause.removeprefix("pause/").split("-")
        assert int(failures) == i + 1
        waits.append(round((int(until) - time.time()) / 60))
        ann.crash()
        ann.status = "stopped"
    assert waits == [2, 4, 8, 16, 32, 60, 60, 60]
    monkeypatch.setattr(ann, "start", real)
    monkeypatch.setattr(lifecycle, "WAKE", 20)
    assert signed_in("Ann", "Ann!").get("/api/whoami").status_code == 200  # a pause is only for routines
    tick()
    assert not ann.having("pause/")


def test_the_checks_of_two_minutes_can_overlap(signed_in, invite, cloud, gateway):
    ann = invite("Ann")
    signed_in("Ann", "Ann!").get("/api/whoami")
    ann.idle["idle_seconds"] = 700
    real, clients = ann.upload, [gateway(), gateway()]

    async def upload(name, chunks):
        await asyncio.sleep(0.5)
        await real(name, chunks)
    ann.upload = upload
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda c: c.get("/cron", headers=CRON).json()["others"][0], clients))
    assert "stopped" in results and ann.calls.count("stop") == 1 and not ann.having("lock") and len(ann.having("backup/")) >= 1


def test_the_store_is_listed_once_for_all_who_are_asleep(invite, cloud, tick, monkeypatch):
    everyone = [invite(f"P{i}") for i in range(5)]
    listed = []
    for own in (cloud, *everyone):
        real = own.names
        monkeypatch.setattr(own, "names", lambda prefix, own=own, real=real: listed.append(own.prefix + prefix) or real(prefix))
    assert tick() == "asleep" and sorted(listed) == ["failed/", "next/", "people/", "person/"]


# The owner's script


@pytest.fixture
def prepared(monkeypatch, quick):
    done = []

    async def prepare(cloud, create=True):
        done.append(cloud.id)
    monkeypatch.setattr(provision, "prepare", prepare)
    return done


def shown(capsys):
    text = capsys.readouterr().out
    return text.split("Password: ")[1].split()[0]


def test_adding_and_resetting(cloud, prepared, capsys, gateway):
    asyncio.run(people.add(cloud, " Ann  Lee "))
    password = shown(capsys)
    (id,) = prepared
    assert login(gateway(), "ann lee", password).status_code == 303
    assert not any(password.encode() in data for data in cloud.data.values())
    for same in ("annlee", "ANN LEE", "", "  ", "a\u200bb", "x" * 41):
        with pytest.raises(SystemExit):
            asyncio.run(people.add(cloud, same))
    asyncio.run(people.reset(cloud, "ANNLEE"))
    new = capsys.readouterr().out.split("again: ")[1].split()[0]
    assert [login(gateway(), "Ann Lee", p).status_code for p in (password, new)] == [401, 303]
    assert len(cloud.having(f"people/{id}/")) == 1
    asyncio.run(people.show(cloud))
    assert "Ann Lee" in capsys.readouterr().out
    for i in range(people.MOST - 1):
        asyncio.run(people._save(cloud, secrets.token_hex(8), f"P{i}", auth.hashed("x")))
    with pytest.raises(SystemExit, match="most"):
        asyncio.run(people.add(cloud, "One more"))


def test_nobody_is_added_when_the_sandbox_fails(cloud, monkeypatch):
    async def prepare(cloud, create=True):
        raise RuntimeError
    monkeypatch.setattr(provision, "prepare", prepare)
    with pytest.raises(RuntimeError):
        asyncio.run(people.add(cloud, "Ann"))
    assert not cloud.stored and all(friend.destroyed for friend in cloud.friends.values())


def test_a_newer_password_counts_also_if_the_clock_is_behind(cloud, invite, monkeypatch, gateway, capsys):
    invite("Ann")
    real = time.time
    monkeypatch.setattr(people.time, "time", lambda: real() - 1000)
    asyncio.run(people.reset(cloud, "Ann"))
    monkeypatch.undo()
    assert login(gateway(), "Ann", capsys.readouterr().out.split("again: ")[1].split()[0]).status_code == 303


@pytest.fixture
def leaving(cloud, invite, monkeypatch, quick):
    """Ann with everything a person can have, and Bob, who stays."""
    ann, bob = invite("Ann"), invite("Bob")
    for own in (ann, bob, cloud):
        for name in ("start/a", "next/1", "backup/1", "backup/2", "pause/1-1"):
            own.put(name)
    monkeypatch.setattr("builtins.input", lambda _: "Ann")
    before = set(cloud.having("")) - {n for n in cloud.having("") if ann.id in n}
    return ann, before


def test_removing_deletes_everything_of_one_person(cloud, leaving, capsys, gateway):
    ann, others = leaving
    asyncio.run(people.remove(cloud, "ann"))
    assert set(cloud.having("")) == others and ann.destroyed and "couldn't all be disconnected" in capsys.readouterr().out
    assert login(gateway(), "Ann", "Ann!").status_code == 401


@pytest.mark.parametrize("access_left", [False, True])
def test_removing_disconnects_the_apps_first(cloud, leaving, capsys, signed_in, monkeypatch, gateway, access_left):
    ann, others = leaving
    signed_in("Ann", "Ann!").get("/api/whoami")
    ann.apps = ["calendarmcp", "docsmcp", "notion", "local"]
    ann.access_left = access_left
    cron, real = gateway(), cloud.names

    async def names(prefix):
        if prefix.endswith("disconnected"):
            assert not ann.destroyed
            await asyncio.to_thread(cron.get, "/cron", headers=CRON)
        return await real(prefix)
    monkeypatch.setattr(cloud, "names", names)
    asyncio.run(people.remove(cloud, "Ann"))
    assert not ann.apps and ann.destroyed and ("couldn't" in capsys.readouterr().out) == access_left
    assert {n for n in cloud.having("") if not n.startswith("failed/")} == {n for n in others if "/pause/" not in n}


def test_removing_can_be_interrupted_anywhere(cloud, leaving, gateway, monkeypatch):
    ann, others = leaving
    client = gateway()

    class Interrupted(Exception):
        pass

    steps, stop_at = 0, 0

    def interrupting(real):
        async def call(*a, **k):
            nonlocal steps
            steps += 1
            if steps == stop_at:
                raise Interrupted
            return await real(*a, **k)
        return call

    started = {k: v for k, v in cloud.stored.items()}, dict(cloud.data)
    for name in ("add", "remove", "destroy"):
        for own in (cloud, ann):
            monkeypatch.setattr(own, name, interrupting(getattr(own, name)))
    while True:
        cloud.stored.clear(), cloud.stored.update(started[0]), cloud.data.update(started[1])
        ann.destroyed, steps, stop_at = False, 0, stop_at + 1
        try:
            asyncio.run(people.remove(cloud, "Ann"))
            break
        except Interrupted:
            stop, stop_at = stop_at, 0
            if cloud.having(f"people/{ann.id}/removed"):
                assert login(client, "Ann", "Ann!", f"a{stop}").status_code == 401
            else:
                assert stop == 1 or not cloud.having(f"people/{ann.id}/")
            if ann.having("lock"):
                ann.put("lock", age=lifecycle.LOCK + 1)
            if cloud.having(f"people/{ann.id}/"):
                name = "Ann" if any(n.split("/")[2][0].isdigit() for n in cloud.having(f"people/{ann.id}/")) else ann.id
                monkeypatch.setattr("builtins.input", lambda _, name=name: name)
                asyncio.run(people.remove(cloud, name))
                monkeypatch.setattr("builtins.input", lambda _: "Ann")
            assert {n for n in cloud.having("") if not n.startswith("failed/")} == others and ann.destroyed
            stop_at = stop
    assert stop_at > 6


def test_the_mark_that_keeps_someone_out_is_deleted_last(cloud, leaving, monkeypatch):
    ann, _ = leaving
    folder, real, there = f"people/{ann.id}/", cloud.remove, []

    async def remove(names, tag=None):
        if folder + "removed" in names:
            there.append(cloud.having(folder))
        await real(names, tag)
    monkeypatch.setattr(cloud, "remove", remove)
    asyncio.run(people.remove(cloud, "Ann"))
    assert there == [[folder + "removed"]]


def test_a_backup_that_ends_during_the_removal_leaves_nothing(cloud, leaving, monkeypatch):
    ann, others = leaving
    real = ann.remove

    async def remove(names, tag=None):
        await real(names, tag)
        if "backup/1" in names:
            ann.put("backup/late")
    monkeypatch.setattr(ann, "remove", remove)
    asyncio.run(people.remove(cloud, "Ann"))
    assert set(cloud.having("")) == others


def test_nothing_is_deleted_without_the_name_as_an_answer(cloud, leaving, monkeypatch):
    ann, _ = leaving
    before = dict(cloud.stored)
    monkeypatch.setattr("builtins.input", lambda _: "y")
    with pytest.raises(SystemExit):
        asyncio.run(people.remove(cloud, "Ann"))
    assert cloud.stored == before and not ann.destroyed


@pytest.mark.parametrize("script, args", [
    ("people", ["list"]), ("people", ["remove", "Ann Lee"]), ("people", ["google", "Ann", "off"]), ("provision", []), ("provision", ["--hold"]),
])
def test_without_access_the_scripts_say_what_to_run(script, args):
    folder = Path(people.__file__).parent
    for env, missing in (({}, "VERCEL_OIDC_TOKEN and BLOB_STORE_ID missing"), ({"VERCEL_OIDC_TOKEN": "s3cret"}, "BLOB_STORE_ID missing")):
        done = subprocess.run([sys.executable, f"{script}.py", *args], cwd=folder, env=env, capture_output=True, text=True, check=False)
        assert done.returncode == 1 and done.stderr.startswith(missing) and "Traceback" not in done.stderr and "s3cret" not in done.stderr
        assert "must not add BLOB_READ_WRITE_TOKEN" in done.stderr
        assert f"vercel env run -- uv run python {shlex.join([f'{script}.py', *args])}\n" in done.stderr


# Working on a sandbox from outside


@pytest.mark.parametrize("name", ["", "Ann"])
def test_no_gateway_touches_a_sandbox_while_it_is_updated(cloud, invite, signed_in, tick, monkeypatch, name):
    own = invite("Ann") if name else cloud
    client = signed_in(name, "Ann!" if name else PASSWORD)
    during = []

    async def install(*_):
        own.status = "running"  # without Index
        own.put(f"next/{int(time.time())}")
        for status in ("running", "stopped"):
            own.status = status
            during.append(await asyncio.to_thread(tick))
            during.append((await asyncio.to_thread(client.get, "/api/whoami")).json())
        own.status = "stopped"
    monkeypatch.setattr(provision, "_install", install)
    own.name = "index"
    asyncio.run(provision.prepare(own))
    assert not own.calls and not own.starts and not own.having("away/") and not own.having("lock") and not own.having("pause/")
    assert during[1::2] == [{"detail": "Index is waking up"}] * 2
    assert client.get("/api/whoami").status_code == 200


def test_an_update_that_crashed_does_not_keep_the_gateway_away_for_long(cloud, signed_in, monkeypatch, quick):
    client = signed_in()
    asyncio.run(lifecycle.keep_away(cloud))
    assert client.get("/api/whoami").status_code == 503
    with pytest.raises(RuntimeError, match="already working"):
        asyncio.run(lifecycle.keep_away(cloud))
    real = time.time
    monkeypatch.setattr(lifecycle.time, "time", lambda: real() + lifecycle.AWAY + 1)
    assert client.get("/api/whoami").status_code == 200


def test_updating_everyone_goes_on_after_a_failure_and_says_who(cloud, invite, monkeypatch, capsys):
    ids = [invite(name).id for name in ("Ann", "Bob")]
    seen = []

    async def prepare(own, create=True):
        seen.append((own.id, create))
        own.name = f"index-{own.id}".removesuffix("-")
        if own.id == ids[0]:
            raise RuntimeError("no luck")
    monkeypatch.setattr(provision, "prepare", prepare)
    monkeypatch.setattr(provision, "owners_computer", lambda: cloud)
    with pytest.raises(SystemExit, match=ids[0]) as failed:
        asyncio.run(provision.main(all=True))
    assert ids[1] not in str(failed.value) and "no luck" in capsys.readouterr().err
    assert seen[0] == ("", True) and sorted(seen[1:]) == sorted((id, False) for id in ids)


@pytest.mark.parametrize("found, good", [
    (None, False), (("allow-all", None), False), (("custom", None), False), (("custom", provision.POLICY.subnets.deny[1:]), False),
    (("custom", provision.POLICY.subnets.deny[::-1]), True),
])
def test_a_friends_sandbox_is_only_used_with_the_network_policy(monkeypatch, found, good):
    policy = found and SimpleNamespace(mode=found[0], subnets=found[1] and SimpleNamespace(deny=found[1]))
    did = []

    async def run_command(*args, **_):
        did.append(args[0])
        return SimpleNamespace(returncode=0, stdout=b"/tmp/x", stderr=b"")

    async def nothing(*_, **options):
        did.extend(options)

    async def handle(name):
        return SimpleNamespace(
            status="stopped", network_policy=policy, update=nothing, stop=nothing, run_command=run_command, fs=SimpleNamespace(write_bytes=nothing),
        )
    monkeypatch.setattr(provision.sandbox, "get_sandbox", handle)
    monkeypatch.setattr(provision.sandbox, "resume_sandbox", handle)
    monkeypatch.setattr(provision, "bundle", lambda: b"")
    if good:
        asyncio.run(provision._install("index-x", provision.POLICY, False))
        assert did == ["network_policy", "mktemp", "sudo"]
    else:
        with pytest.raises(RuntimeError, match="network policy"):
            asyncio.run(provision._install("index-x", provision.POLICY, False))
        assert did == ["network_policy"]


@pytest.fixture
def install(tmp_path):
    """Runs INSTALL without root, in a folder of the test's."""
    tools, code, home = tmp_path / "tools", tmp_path / "opt", tmp_path / "home"
    tools.mkdir(), home.mkdir()
    for name, does in {
        "id": "exit 0", "chown": "exit 0", "sudo": 'shift 2; [ "$1" = sudo ] && exit 1; exec "$@"',
        "uv": 'mkdir -p .venv/bin; cp python .venv/bin/python; chmod +x .venv/bin/python; [ ! -e fail ]',
    }.items():
        (tools / name).write_text(f"#!/bin/sh\n{does}\n")
        (tools / name).chmod(0o755)
    script = provision.INSTALL.replace(provision.FOLDER, str(code)).replace(f"/home/{provision.USER}", str(home))

    def run(version, python="exit 0", fail=False):
        source, archive = tmp_path / "source", tmp_path / "sent" / "index.tar.gz"
        source.mkdir(exist_ok=True), archive.parent.mkdir()
        (source / "version").write_text(version)
        (source / "python").write_text(f"#!/bin/sh\n{python}\n")
        (source / "fail").unlink(missing_ok=True)
        if fail:
            (source / "fail").touch()
        subprocess.run(["tar", "-czf", archive, "-C", source, "."], check=True)
        result = subprocess.run(["bash", "-c", script, "install", archive], check=False, env={"PATH": f"{tools}:/usr/bin:/bin"}, capture_output=True)
        if archive.parent.exists():
            archive.unlink(), archive.parent.rmdir()
        return result.returncode, (code / "version").read_text() if code.exists() else None

    run.code = code
    return run


def test_installing_keeps_the_old_code_until_the_new_works_and_can_be_repeated(install):
    assert install("1") == (0, "1") and install("2") == (0, "2")
    assert install("3", python="exit 1")[1] == "2" and install("3", python="exit 1")[0]
    assert install("3", fail=True)[0] and install("4") == (0, "4")
    install.code.rename(install.code.with_suffix(".old"))  # as if stopped between the two moves
    assert install("5") == (0, "5") and not install.code.with_suffix(".old").exists()
