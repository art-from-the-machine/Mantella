"""One change of the memory files at a time. A conversation that is being saved and a story that goes on (World Stories) can add to the
same file from different threads. Only held while a file is read and written, never while a language model is asked."""
import threading

memory_files_lock = threading.RLock()
