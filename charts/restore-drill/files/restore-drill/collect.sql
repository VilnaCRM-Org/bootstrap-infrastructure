-- What the restore drill compares, read by the owner of one database.
\set ON_ERROR_STOP on
SET TimeZone = 'UTC';
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT 'lsn', pg_current_wal_lsn() - '0/0'::pg_lsn;
SELECT 'smoke', (:smoke);
-- Number of rows and a sum of row hashes, which does not depend on their order.
SELECT CASE WHEN has_table_privilege(c.oid, 'SELECT') THEN
         format('SELECT ''table'', %L, count(*), coalesce(sum(hashtextextended(drill_row::text, 0)), 0) FROM %I.%I AS drill_row',
                n.nspname || '.' || c.relname, n.nspname, c.relname)
       ELSE format('SELECT ''unreadable'', %L', n.nspname || '.' || c.relname) END
FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND c.relpersistence = 'p'
  AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%'
ORDER BY n.nspname, c.relname
\gexec
SELECT 'done';
