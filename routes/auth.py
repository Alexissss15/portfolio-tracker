from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_user, logout_user, login_required, current_user
from flask_bcrypt import Bcrypt

from database import db
from models.user import User

bp = Blueprint("auth", __name__)
bcrypt = Bcrypt()


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    error = None
    if request.method == "POST":
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and bcrypt.check_password_hash(user.password_hash, password):
            login_user(user, remember=request.form.get("remember") == "on")
            return redirect(request.args.get("next") or url_for("dashboard.index"))
        error = "Email ou mot de passe incorrect."

    return render_template("auth/login.html", error=error)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.index"))

    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email    = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm  = request.form.get("confirm", "")

        if not username or not email or not password:
            error = "Tous les champs sont obligatoires."
        elif len(password) < 8:
            error = "Mot de passe trop court (min 8 caractères)."
        elif password != confirm:
            error = "Les mots de passe ne correspondent pas."
        elif User.query.filter_by(email=email).first():
            error = "Cet email est déjà utilisé."
        elif User.query.filter_by(username=username).first():
            error = "Ce nom d'utilisateur est déjà pris."
        else:
            hashed = bcrypt.generate_password_hash(password).decode("utf-8")
            user = User(username=username, email=email, password_hash=hashed)
            db.session.add(user)
            db.session.commit()
            login_user(user)
            return redirect(url_for("dashboard.index"))

    return render_template("auth/register.html", error=error)


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
