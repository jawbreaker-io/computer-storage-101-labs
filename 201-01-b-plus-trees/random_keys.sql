-- Random keys against ordered keys in a real PostgreSQL index.
-- For the lab in Storage Algorithms 201, episode 1.
--
--     psql -f random_keys.sql                 ten million rows, a few minutes, about 2.5 GB of disk
--     psql -v rows=1000000 -f random_keys.sql a quick look
--
-- Run it on a test server that you own, with nothing else writing to it. It needs a
-- superuser, for CHECKPOINT and the pgstattuple extension, and PostgreSQL 14 or later.
-- It makes a schema called btree_lab, and drops it at the end.
--
-- Both keys are 16-byte UUIDs. "random" is version 4. "ordered" has the layout of version 7:
-- the time in milliseconds, then a counter, then random bits. On PostgreSQL 18 you could
-- use uuidv7() instead.
--
-- Copyright 2026 Jawbreaker Labs, LLC. MIT License.
\set ON_ERROR_STOP on
\set QUIET on
\if :{?rows}
\else
  \set rows 10000000
\endif
create extension if not exists pgstattuple;
create schema btree_lab;
set search_path = btree_lab, public;

create function ordered_key(i bigint) returns uuid language sql volatile as $$
  select encode(substring(int8send(1766500000000 + i / 10) from 3)         -- ten keys a millisecond
             || substring(int4send((28672 + (i % 10) * 400)::int) from 3)  -- version 7, then a counter
             || substring(uuid_send(gen_random_uuid()) from 9), 'hex')::uuid
$$;
create table ordered (id uuid primary key);
create table random  (id uuid primary key);

create procedure add_rows(target text, first bigint, last bigint) language plpgsql as $$
declare
  key text := case target when 'random' then 'gen_random_uuid()' else 'btree_lab.ordered_key(i)' end;
begin
  while first <= last loop                                                 -- 10,000 rows to a transaction
    execute format('insert into btree_lab.%I select %s from generate_series(%s::bigint, %s::bigint) i',
                   target, key, first, least(first + 9999, last));
    commit;
    first := first + 10000;
  end loop;
end $$;

create view shape as
  select name as keys, round(index_size / 1e6) as index_mb, tree_level + 1 as levels,
         leaf_pages, internal_pages as pages_above, avg_leaf_density as leaf_percent_full
  from (values ('ordered'), ('random')) t(name), lateral pgstatindex('btree_lab.' || name || '_pkey');

\echo Filling both tables...
call add_rows('ordered', 1, :rows);
call add_rows('random', 1, :rows);
select * from shape order by keys;

\echo Now a tenth as many again, straight after a checkpoint. WAL is the log.
checkpoint;
select pg_current_wal_insert_lsn() as a \gset
call add_rows('ordered', :rows + 1, :rows + :rows / 10);
select pg_current_wal_insert_lsn() as b \gset
checkpoint;
select pg_current_wal_insert_lsn() as c \gset
call add_rows('random', :rows + 1, :rows + :rows / 10);
select pg_current_wal_insert_lsn() as d \gset
select 'ordered' as keys, round((:'b'::pg_lsn - :'a'::pg_lsn) / 1e6) as wal_mb
union all select 'random', round((:'d'::pg_lsn - :'c'::pg_lsn) / 1e6);
select * from shape order by keys;

set client_min_messages = warning;
drop schema btree_lab cascade;
