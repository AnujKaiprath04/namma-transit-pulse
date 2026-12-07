# ADR 0002: Delta Lake with bronze / silver / gold layers

**Status:** accepted

Delta gives ACID writes on object storage, MERGE for idempotent upserts, time travel for
debugging and exactly-once sinks for Structured Streaming. Bronze keeps raw strings so silver can
be rebuilt when a parsing rule changes; gold holds small marts sized for API reads.

Write strategy per layer: bronze replaces one `_feed_version` partition (`replaceWhere`), silver
dimensions use MERGE (deleting rows missing from the new feed), and large silver facts plus gold
marts use atomic overwrites, which are as idempotent as MERGE and much cheaper for full
recomputes.
