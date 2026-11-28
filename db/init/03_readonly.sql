-- Defense layer #0: DB itself refuses writes, even if every other guard fails.
CREATE ROLE text2sql_ro LOGIN PASSWORD 'ro_pass';
GRANT CONNECT ON DATABASE pagila TO text2sql_ro;
GRANT USAGE ON SCHEMA public TO text2sql_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO text2sql_ro;
ALTER ROLE text2sql_ro SET default_transaction_read_only = on;
ALTER ROLE text2sql_ro SET statement_timeout = '5s';
ALTER ROLE text2sql_ro CONNECTION LIMIT 5;
