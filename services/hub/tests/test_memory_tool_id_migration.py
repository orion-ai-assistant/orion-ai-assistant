"""Tool choices saved under the memory tools' old ids are renamed in the database once (registry.migrate_memory_tool_ids);
the code itself knows only the current ids. On a throwaway real PostgreSQL (test_memory_search)."""
import json

from orion.kernel import registry

from test_memory_search import PostgresMemoryCase


async def sql(query, *args, fetch=False):
    conn = await registry._connect()
    try:
        return await (conn.fetch if fetch else conn.fetchval)(query, *args)
    finally:
        await conn.close()


class ToolIdMigrationTests(PostgresMemoryCase):
    async def test_a_chat_and_the_settings_carry_the_old_choices_over_to_the_new_ids(self):
        await registry.upsert_chat('c1', 'u1')
        await registry.upsert_chat('c2', 'u1')
        old = {'categories': {'memory': True}, 'functions': {'hafizada_ara': True, 'add_memory': False, 'remember': True,
                                                              'get_current_time': True}}
        await sql("update orion_chats set tool_selection = $1::jsonb where id = 'c1'", json.dumps(old))
        await sql("update orion_chats set tool_selection = $1::jsonb where id = 'c2'",
                  json.dumps({'categories': {}, 'functions': {'delete_memory': False}}))
        await sql("insert into orion_settings (user_id, key, value) values ('u1', 'tool_selection', $1)", json.dumps(old))

        self.assertEqual(await registry.migrate_memory_tool_ids(), 4)  # c1 and the setting, each by two old ids

        c1 = json.loads(await sql("select tool_selection::text from orion_chats where id = 'c1'"))
        self.assertEqual(c1['functions'], {'search_memory': True, 'remember': True, 'get_current_time': True})  # `remember` already saved: kept.
        self.assertEqual(c1['categories'], {'memory': True})
        c2 = json.loads(await sql("select tool_selection::text from orion_chats where id = 'c2'"))
        self.assertEqual(c2['functions'], {'delete_memory': False})
        setting = json.loads(await sql("select value from orion_settings where key = 'tool_selection'"))
        self.assertEqual(setting['functions'], {'search_memory': True, 'remember': True, 'get_current_time': True})
        self.assertEqual(await registry.migrate_memory_tool_ids(), 0)  # Nothing left to do.
