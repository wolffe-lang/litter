# Cases

One JSON object a line in `*.jsonl` files here; `tools/oracle` runs each against
the pinned oracle for its tool and against litter, and compares the bytes. The
format is in the header of `tools/oracle.py`. Each file holds one family of
one program's rows, named `PROGRAM-FAMILY.jsonl`.
