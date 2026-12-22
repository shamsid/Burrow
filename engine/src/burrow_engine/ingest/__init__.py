"""File import (M1-01 to M1-05): register, fingerprint, parse, OCR, chunk, embed.

Each file is one ``ingest_file`` job whose ``step`` column records the last
finished step, so a crash or quit picks up where it stopped.
"""
