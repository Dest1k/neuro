"""Offline checks for a two-turn header and a single turn's user input."""
import unittest
from copy import deepcopy

from current_input import current_input


THREAD = "synthetic-thread"
NOW = "current"
PREVIOUS = "previous"


def headers():
    return dict(itemsRevision="v1", nextCursor="older-turns", data=[
        dict(id=NOW, rootTurnId=NOW, status="inProgress", startedAt=20,
             completedAt=None, itemsView="notLoaded", items=[]),
        dict(id=PREVIOUS, status="completed", completedAt=20,
             itemsView="notLoaded", items=[]),
    ])


def message(identifier="input"):
    item = dict(id=identifier, type="userMessage", clientId="synthetic-client",
                content=[dict(type="text", text="example", text_elements=[])])
    return dict(turnId=NOW, startedAtMs=20100, completedAtMs=20200, item=item)


def command(identifier):
    return dict(turnId=NOW, outputDeferred=True,
                item=dict(id=identifier, type="commandExecution"))


def page(*rows, cursor=None):
    return dict(data=list(rows), nextCursor=cursor, backwardsCursor="do-not-follow")


class Evidence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.before = headers()
        self.after = headers()
        self.pages = [page(message())]
        self.calls = []
        self.reads = 0

    async def call(self, method, params):
        self.calls.append(method)
        if method == "thread/turns/list":
            self.assertEqual(params, dict(threadId=THREAD, limit=2,
                                          sortDirection="desc", itemsView="notLoaded"))
            return deepcopy(self.before if len(self.calls) == 1 else self.after)
        self.assertEqual(method, "thread/items/list")
        expected = dict(threadId=THREAD, turnId=NOW, limit=100,
                        sortDirection="asc", deferImages=True,
                        deferOutput=dict(commandExecution=True, mcpToolCall=True))
        if self.reads:
            expected["cursor"] = self.pages[self.reads - 1]["nextCursor"]
        self.assertEqual(params, expected)
        self.assertLess(self.reads, len(self.pages))
        self.reads += 1
        return deepcopy(self.pages[self.reads - 1])

    async def reject(self):
        self.calls.clear()
        self.reads = 0
        with self.assertRaises((ValueError, KeyError, TypeError)):
            await current_input(self.call, THREAD, NOW)

    async def test_only_current_turn_and_both_headers(self):
        self.pages = [page(command("a"), cursor="opaque"),
                      page(message(), command("b"), cursor="tail"),
                      page(command("c"))]
        current, previous = await current_input(self.call, THREAD, NOW)
        self.assertEqual(self.calls, ["thread/turns/list"] +
                         ["thread/items/list"] * 3 + ["thread/turns/list"])
        self.assertEqual(previous, headers()["data"][1])
        self.assertEqual(current["items"], [dict(message()["item"],
                                                 startedAtMs=20100, completedAtMs=20200)])

    async def test_last_item_of_last_allowed_page(self):
        self.pages = [page(*(command(f"{i}-{j}") for j in range(100)),
                           cursor=str(i + 1)) for i in range(16)]
        self.pages[-1]["data"][-1] = message()
        self.pages[-1]["nextCursor"] = None
        current, _ = await current_input(self.call, THREAD, NOW)
        self.assertEqual(self.reads, 16)
        self.assertEqual(current["items"][0]["id"], "input")

    async def test_sixteenth_page_still_has_continuation(self):
        self.pages = [page(message(), cursor="0")] + [
            page(command(str(i)), cursor=str(i)) for i in range(1, 16)]
        await self.reject()
        self.assertEqual(self.reads, 16)

    async def test_missing_or_malformed_page(self):
        for result in (page(), {}, dict(data=[message()]), dict(nextCursor=None),
                       dict(data="bad", nextCursor=None),
                       page(message(), *(command(str(i)) for i in range(100)))):
            with self.subTest(keys=list(result)):
                self.pages = [result]
                await self.reject()

    async def test_invalid_or_repeated_cursor(self):
        for cursor in ("", 1, False, {}, []):
            with self.subTest(cursor=cursor):
                self.pages = [page(message(), cursor=cursor)]
                await self.reject()
        self.pages = [page(message(), cursor="a"), page(command("a"), cursor="b"),
                      page(command("b"), cursor="a")]
        await self.reject()
        self.assertEqual(self.reads, 3)

    async def test_duplicate_or_missing_input(self):
        for pages in ([page(command("a"))], [page(message(), message("other"))],
                      [page(message(), cursor="more"), page(message("other"))],
                      [page(message(), cursor="more"), page(command("input"))]):
            with self.subTest(pages=len(pages)):
                self.pages = pages
                await self.reject()

    async def test_foreign_turn_even_on_later_non_user_item(self):
        for row in (message(), command("foreign")):
            row["turnId"] = PREVIOUS
            self.pages = [page(message(), cursor="more"), page(row)]
            await self.reject()

    async def test_incomplete_user_evidence(self):
        for key in ("startedAtMs", "completedAtMs", "turnId", "item"):
            with self.subTest(key=key):
                row = message()
                del row[key]
                self.pages = [page(row)]
                await self.reject()
        for fields in (dict(outputDeferred=True), dict(outputDeferred=0),
                       dict(startedAtMs=True), dict(completedAtMs=None)):
            self.pages = [page(dict(message(), **fields))]
            await self.reject()

    async def test_invalid_item_fields_and_conflicting_times(self):
        for fields in (dict(id=""), dict(id=1), dict(type=""), dict(type=None),
                       dict(startedAtMs=20101), dict(completedAtMs=20201)):
            row = message()
            row["item"].update(fields)
            self.pages = [page(row)]
            await self.reject()

    async def test_revision_and_header_changes(self):
        for revision in (None, "", 1, "v2"):
            with self.subTest(revision=revision):
                self.after = dict(headers(), itemsRevision=revision)
                await self.reject()
        self.after = headers()
        self.after["data"][1]["id"] = "other-predecessor"
        await self.reject()
        self.after = headers()
        self.after["data"].reverse()
        await self.reject()

    async def test_initial_headers_must_identify_this_pair(self):
        for index, fields in ((0, dict(id="other")), (0, dict(rootTurnId="other")),
                              (0, dict(status="completed")), (0, dict(completedAt=30)),
                              (1, dict(id=NOW)), (1, dict(status="inProgress")),
                              (1, dict(completedAt=21)), (1, dict(completedAt=True)),
                              (1, dict(itemsView="full")), (0, dict(items=[{}]))):
            with self.subTest(index=index, fields=fields):
                self.before = headers()
                self.before["data"][index].update(fields)
                await self.reject()
                self.assertEqual(self.reads, 0)
        self.before = headers()
        self.before["data"].pop()
        await self.reject()
        self.assertEqual(self.reads, 0)

    async def test_transport_failure_is_not_retried(self):
        async def broken(method, params):
            if method == "thread/items/list":
                self.reads += 1
                raise ConnectionError
            return await self.call(method, params)

        with self.assertRaises(ConnectionError):
            await current_input(broken, THREAD, NOW)
        self.assertEqual(self.reads, 1)


if __name__ == "__main__":
    unittest.main()
