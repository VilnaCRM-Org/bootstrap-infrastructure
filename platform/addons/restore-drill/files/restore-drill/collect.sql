-- What the restore drill compares, read by the owner of one database.
\set ON_ERROR_STOP on
SET TimeZone = 'UTC';
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT 'lsn', pg_current_wal_lsn() - '0/0'::pg_lsn;
SELECT 'smoke', (:smoke);
-- Number of rows, a sum of row hashes, which does not depend on their order, and how many
-- rows were ever written: a row that came and went again leaves the first two as they were.
SELECT CASE WHEN has_table_privilege(c.oid, 'SELECT') THEN
         format('SELECT ''table'', %L, count(*), coalesce(sum(hashtextextended(drill_row::text, 0)), 0), %s FROM %I.%I AS drill_row',
                n.nspname || '.' || c.relname,
                pg_stat_get_tuples_inserted(c.oid) + pg_stat_get_tuples_updated(c.oid) + pg_stat_get_tuples_deleted(c.oid),
                n.nspname, c.relname)
       ELSE format('SELECT ''unreadable'', %L', n.nspname || '.' || c.relname) END
FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND c.relpersistence = 'p'
  AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg\_%'
ORDER BY n.nspname, c.relname
\gexec
SELECT 'done';
