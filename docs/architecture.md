# Architecture

See the Mermaid diagram in the root README. This page will grow with the streaming and serving
layers.

## Storage layout

All Delta tables live under `LAKE_ROOT` (`s3a://lakehouse` locally on MinIO, an S3 bucket on
AWS, or a local folder for tests):

```
<LAKE_ROOT>/bronze/gtfs_<file>      partitioned by _feed_version
<LAKE_ROOT>/silver/<table>
<LAKE_ROOT>/gold/<table>
```

## Batch flow

`download_gtfs` -> `bronze_gtfs` -> `silver_gtfs` -> `gold_network`. Each step reads only
from the previous layer, so any layer can be rebuilt from the one before it.
