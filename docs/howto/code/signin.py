"""The sign-in how-to: sign up, sign in, protected pages, sign out and a password reset, in one runnable file.

``USERS`` stands in for your user table; every place that touches it is a function you would point at
your database. Run it with:  python signin.py --dev
"""

from itertools import count

from pydantic import BaseModel, Field

from rational import (
    App,
    Button,
    Card,
    Container,
    FieldError,
    Form,
    Heading,
    Input,
    Link,
    Page,
    Router,
    State,
    Text,
    local_path,
)
from rational.accounts import Accounts
from rational.backend import Service, remote
from rational.bots import limit, parse_rate
from rational.mail import Console, Mailer
from rational.security import InvalidToken, ahash_password, averify_password

# -- the users: replace with your database ------------------------------------------------------------

USERS: dict[int, dict] = {}
_ids = count(1)


def find_by_email(email: str) -> dict | None:
    return next((u for u in USERS.values() if u["email"] == email.strip().lower()), None)


# -- who is signed in ---------------------------------------------------------------------------------

app = App(title="Sign in", login_path="/login")


@app.authenticate
async def current_user(ctx):
    """Runs once per request. The session holds only the user's id; the user is loaded fresh, so a
    deleted account is signed out at its next request."""
    session = ctx.peek_session()
    user = USERS.get(session.user) if session is not None else None
    if user is None or session.get("stamp") != accounts.session_stamp(user):
        return None  # nobody, or the password changed since this browser signed in
    return {"id": user["id"], "name": user["name"], "email": user["email"]}


def start_session(session, user):
    session.login(user["id"])  # also gives the session a new id
    session["stamp"] = accounts.session_stamp(user)  # ends this session when the password changes


# -- sign up and sign in ------------------------------------------------------------------------------

router = Router()
PER_ACCOUNT = parse_rate("30/hour")  # sign-in attempts on one account


class SignUpForm(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=8, max_length=200)


class SignInForm(BaseModel):
    email: str
    password: str


def credentials_form(*fields, button: str, on_submit):
    return Form(*fields, Button(button, type="submit", full_width=True), on_submit=on_submit)


@router.page("/signup")
class SignUp(Page):
    title = "Create an account"

    @limit("10/hour")  # hashing a password is slow on purpose: nobody may ask for it all day
    async def create(self, form: SignUpForm):
        if find_by_email(form.email):
            raise FieldError("email", "An account with this email already exists")
        user = {
            "id": next(_ids),
            "name": form.name.strip(),
            "email": form.email.lower(),
            "password": await ahash_password(form.password),  # never store the password itself
        }
        USERS[user["id"]] = user
        start_session(self.context.session, user)
        self.navigate("/account")

    def render(self):
        return Container(
            Card(
                Heading("Create an account", level=1),
                credentials_form(
                    Input("Name", name="name", required=True, autocomplete="name"),
                    Input("Email", name="email", type="email", required=True, autocomplete="email"),
                    Input("Password", name="password", type="password", required=True, autocomplete="new-password"),
                    button="Sign up",
                    on_submit=self.create,
                ),
                Link("I already have an account", href="/login"),
            ),
            max_width=420,
        )


@router.page("/login")
class Login(Page):
    title = "Sign in"
    next_url = State("/account")

    def mount(self):  # the page's own request holds ?next=...; an event's does not
        self.next_url = local_path(self.context.request.query_params.get("next"), "/account")

    @limit("5/minute")  # slows down someone guessing passwords
    async def sign_in(self, form: SignInForm):
        email = form.email.strip().lower()
        await app.limiter.hit("sign-in", PER_ACCOUNT, self.context, key=email)  # from however many addresses
        user = find_by_email(email)
        # With no such user this does the same work and says no, so a failed sign-in takes the same time
        # whether or not the account exists. The message is the same too.
        if not await averify_password(form.password, user["password"] if user else None) or user is None:
            raise FieldError("password", "Wrong email or password")
        start_session(self.context.session, user)
        self.navigate(self.next_url)

    def render(self):
        return Container(
            Card(
                Heading("Sign in", level=1),
                credentials_form(
                    Input("Email", name="email", type="email", required=True, autocomplete="username"),
                    Input("Password", name="password", type="password", required=True, autocomplete="current-password"),
                    button="Sign in",
                    on_submit=self.sign_in,
                ),
                Link("Forgot your password?", href="/forgot-password"),
                Link("Create an account", href="/signup"),
            ),
            max_width=420,
        )


# -- a page only signed-in visitors see, and signing out ---------------------------------------------


@router.page("/account", auth="required")  # anonymous visitors go to /login?next=/account
class Account(Page):
    title = "Your account"

    def sign_out(self):
        self.context.session.logout()  # clears the session and gives it a new id
        self.navigate("/login")

    def render(self):
        user = self.context.user
        return Container(
            Card(
                Heading(f"Hello, {user['name']}", level=1),
                Text(user["email"], muted=True),
                Button("Sign out", variant="outline", on_click=self.sign_out),
            ),
            max_width=420,
        )


# -- a service: the same rule for the page, the API and your components ----------------------------------


@app.service
class AccountService(Service):
    """The signed-in user's account."""

    @remote(auth="required")  # HTTP callers: 401 without a session
    async def whoami(self) -> dict:
        """Who is signed in."""
        return self.require_user()  # also refuses a component that calls this in process (see the guide)


# -- forgotten passwords -------------------------------------------------------------------------------

mailer = Mailer(app, Console(), sender="Sign in <hello@example.com>")  # logs messages; use SMTP() in production


class UserAccounts(Accounts):
    async def find(self, email):
        return find_by_email(email)

    async def get(self, user_id):
        return USERS.get(int(user_id))

    async def save_password(self, user, password_hash):
        user["password"] = password_hash

    def password_of(self, user):
        return user["password"]

    def email_of(self, user):
        return user["email"]

    def user_id(self, user):
        return str(user["id"])


accounts = UserAccounts(app, mailer, base_url="http://127.0.0.1:8000")  # links in emails start with this


class EmailForm(BaseModel):
    email: str


@router.page("/forgot-password")
class ForgotPassword(Page):
    title = "Forgot your password?"
    sent = State(False)

    @limit("5/hour")
    async def send(self, form: EmailForm):
        await accounts.send_reset(form.email)  # sends only if the address has an account
        self.sent = True  # ... and says the same thing either way

    def render(self):
        if self.sent:
            return Container(Card(Text("If that address has an account, we sent it a link.")), max_width=420)
        return Container(
            Card(
                Heading("Forgot your password?", level=1),
                credentials_form(
                    Input("Email", name="email", type="email", required=True, autocomplete="email"),
                    button="Send me a link",
                    on_submit=self.send,
                ),
            ),
            max_width=420,
        )


class NewPasswordForm(BaseModel):
    password: str


@router.page("/reset-password")  # Accounts.reset_path: the link in the email points here
class ResetPassword(Page):
    title = "Choose a new password"
    token = State("")

    def mount(self):
        self.token = self.context.request.query_params.get("token", "")

    async def save(self, form: NewPasswordForm):
        try:
            user = await accounts.reset(self.token, form.password)  # FieldError if it is too short
        except InvalidToken:
            raise FieldError("password", "This link has expired or was already used") from None
        start_session(self.context.session, user)  # every other browser is signed out: the stamp changed
        self.navigate("/account")

    def render(self):
        return Container(
            Card(
                Heading("Choose a new password", level=1),
                credentials_form(
                    Input("New password", name="password", type="password", required=True, autocomplete="new-password"),
                    button="Save",
                    on_submit=self.save,
                ),
            ),
            max_width=420,
        )


app.include(router)

if __name__ == "__main__":
    app.run()
