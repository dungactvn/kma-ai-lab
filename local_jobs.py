"""Bounded FIFO with a single local worker, job IDs and cooperative cancellation."""
import sqlite3
import threading
import uuid
from collections import deque

from job_control import JobCancelled, cancel_token

ACTIVE = {"queued", "running", "cancelling"}


class LocalJobs:
    def __init__(self, work, capacity=4, *, database=None):
        self.work, self.capacity = work, capacity
        self.condition = threading.Condition()
        self.database = database
        self.jobs = database.recover_jobs() if database is not None else {}
        self.pending = deque()
        self.running = None
        self.closed = False
        threading.Thread(target=self.loop, daemon=True, name="kmai-worker").start()

    def persist(self, job):
        if self.database is not None:
            try:
                self.database.save_job_status(job)
            except sqlite3.Error:
                job["status_storage"] = "unavailable"
            else:
                job.pop("status_storage", None)

    def submit(self, config, kind):
        with self.condition:
            if self.closed or len(self.pending) >= self.capacity:
                return None
            job_id = uuid.uuid4().hex
            # Reserve the next slot immediately so clients can observe it as running.
            state = "running" if self.running is None and not self.pending else "queued"
            self.jobs[job_id] = {"id": job_id, "state": state, "kind": kind, "cancel": threading.Event()}
            self.persist(self.jobs[job_id])
            self.pending.append((job_id, config))
            self.condition.notify()
            return self.public(self.jobs[job_id])

    @staticmethod
    def public(job, detail=True):
        return {k: v for k, v in job.items() if k != "cancel" and (detail or k != "result")}

    def snapshot(self, job_id=None):
        with self.condition:
            chosen = self.jobs.get(job_id) if job_id else (
                self.jobs.get(self.running) or next(reversed(self.jobs.values()), None)
            )
            return {"job": self.public(chosen) if chosen else None,
                    "active": [self.public(job, False) for job in self.jobs.values() if job["state"] in ACTIVE]}

    def cancel(self, job_id):
        with self.condition:
            job = self.jobs.get(job_id)
            if not job or job["state"] not in ACTIVE:
                return None
            job["cancel"].set()
            if job_id == self.running:
                job["state"] = "cancelling"
            else:
                self.pending = deque((key, cfg) for key, cfg in self.pending if key != job_id)
                job["state"] = "cancelled"
                self.trim()
            self.persist(job)
            return self.public(job)

    def trim(self):
        for key, job in list(self.jobs.items())[:-24]:
            if job["state"] not in ACTIVE:
                del self.jobs[key]

    def progress(self, job_id, done, total):
        with self.condition:
            job = self.jobs[job_id]
            job["progress"] = {"done": done, "total": total}
            self.persist(job)

    def close(self):
        with self.condition:
            self.closed = True
            for job in self.jobs.values():
                if job["state"] in ACTIVE:
                    job["cancel"].set()
                    job["state"] = "interrupted"
                    self.persist(job)
            self.pending.clear()
            self.condition.notify_all()

    def loop(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.closed)
                if self.closed:
                    return
                job_id, config = self.pending.popleft()
                self.running = job_id
                job = self.jobs[job_id]
                job["state"] = "running"
                self.persist(job)
            token = cancel_token.set(job["cancel"])
            try:
                outcome = self.work(job_id, config, job["kind"])
            except JobCancelled:
                outcome = {"state": "cancelled"}
            finally:
                cancel_token.reset(token)
            with self.condition:
                job.update(outcome)
                self.persist(job)
                self.running = None
                self.trim()
