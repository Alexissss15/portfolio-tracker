from __future__ import annotations
from datetime import datetime
from flask_login import UserMixin
from database import db


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id         = db.Column(db.Integer, primary_key=True)
    email      = db.Column(db.String(255), unique=True, nullable=False, index=True)
    username   = db.Column(db.String(80),  unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    is_admin   = db.Column(db.Boolean, default=False)

    def __repr__(self):
        return f"<User {self.username}>"
