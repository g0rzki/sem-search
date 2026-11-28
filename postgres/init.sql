-- Runs once, on the first start with an empty data volume.
-- Each service owns its database; the *_test databases are for the automated tests.
CREATE DATABASE documents;
CREATE DATABASE search;
CREATE DATABASE documents_test;
CREATE DATABASE search_test;
