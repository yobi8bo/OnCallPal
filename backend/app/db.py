from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row


async def connect() -> AsyncConnection[DictRow]:
    return await AsyncConnection.connect(connect_timeout=3, row_factory=dict_row)
