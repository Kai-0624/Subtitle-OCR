# -*- coding: utf-8 -*-
# A part of the subtitleOCR add-on for NVDA.
# This file is covered by the GNU General Public License, version 2 or later.

"""Process wide guard for the bundled DirectML execution provider.

ONNX Runtime's DirectML provider is not safe when session creation, ``run``
and session disposal overlap, and it has a second, much less obvious failure
mode that this add-on hit in practice:

Destroying the *most recently created* DirectML session while other DirectML
sessions are still alive tears down a device that all of them share.  The next
``run`` on an older session then kills the whole process with an access
violation (``0xC0000005``, Windows reports "该内存不能为 read") and no Python
traceback, so NVDA simply disappears.

The add-on can have more than one engine alive at a time (the tracker and the
region editor preview) and the detector session is recreated when the capture
shape changes, so both patterns are reachable.  Everything that touches a
DirectML session therefore goes through this module:

* :func:`lock` serialises session creation, ``run`` and disposal process wide;
* :func:`own` registers a freshly created session;
* :func:`retireAll` hands sessions back.  They are destroyed immediately only
  when no other DirectML session is owned in the process; otherwise they are
  kept alive (but unused) until the last owner retires its sessions, which is
  the only point where destroying the newest session cannot hurt anybody.

Sessions are held strongly here, so the destructor - the dangerous part -
always runs while the lock is held and never while another DirectML call is in
flight.
"""

from __future__ import annotations

import threading

#: Re-entrant because a ``run`` can happen while a session is being created or
#: retired on the same thread (warm-up and calibration do exactly that).
_LOCK = threading.RLock()

#: Sessions still owned by an engine, in creation order.
_OWNED: list = []
#: Sessions handed back while other DirectML sessions were still owned.
_PENDING: list = []


def lock() -> threading.RLock:
	"""Return the process wide DirectML lock."""
	return _LOCK


def own(session):
	"""Register a newly created DirectML session and return it."""
	with _LOCK:
		_OWNED.append(session)
	return session


def retireAll(sessions) -> None:
	"""Give DirectML sessions back and destroy what is safe to destroy.

	``sessions`` is cleared in place so that the caller does not keep an extra
	reference: the destructor must run under the lock, and it can only do that
	when this module holds the last reference.
	"""
	with _LOCK:
		retired = None
		for retired in sessions:
			try:
				_OWNED.remove(retired)
			except ValueError:
				# Not a DirectML session (a CPU session, or already retired):
				# it can be destroyed without any special handling.
				continue
			_PENDING.append(retired)
		sessions.clear()
		# The loop variable still references the last session, so without this
		# the final destructor would run after the lock had been released --
		# exactly the window this module exists to close.  ``retired`` is
		# defined even for an empty list, so the delete is always safe.
		del retired
		_collect()


def _collect() -> None:
	"""Destroy every handed back session once no owner is left.

	Must be called with the lock held.  Destroying the newest DirectML session
	is only safe when nothing else is going to use the other sessions
	afterwards, which is exactly the condition checked here.
	"""
	if _OWNED or not _PENDING:
		return
	while _PENDING:
		session = _PENDING.pop()
		del session


def ownedCount() -> int:
	with _LOCK:
		return len(_OWNED)


def pendingCount() -> int:
	with _LOCK:
		return len(_PENDING)


def reset() -> None:
	"""Drop every tracked session; only for tests and process shutdown."""
	with _LOCK:
		_OWNED.clear()
		_PENDING.clear()
