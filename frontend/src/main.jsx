import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  BrowserRouter,
  Routes,
  Route,
  Navigate,
  Link,
  NavLink,
  useNavigate,
  useParams,
} from "react-router-dom";
import { api, date } from "./api";
import { Form, Field, useRead, Status } from "./ui";
import Student from "./Student";
import Staff, { Setup } from "./Staff";
import "./style.css";

const roles = {
  student: "Student",
  ta: "Teaching assistant",
  instructor: "Instructor",
};
const authErrorCodes = ["token_expired", "invalid_token", "not_authenticated"];
function isAuthFailure(error) {
  return error?.status === 401 || authErrorCodes.includes(error?.code);
}
const brand = (
  <strong className="brand">
    <i aria-hidden="true">✓</i> VivaFlow
  </strong>
);

function Auth({ register = false, login, message }) {
  const navigate = useNavigate();
  async function submit(data) {
    if (register) {
      await api("/auth/register", "POST", data);
      navigate("/login", { state: { created: true } });
    } else await login(data);
  }
  return (
    <main className="auth">
      <aside>
        {brand}
        <div>
          <small>COMSATS University Islamabad</small>
          <h1>
            Lab vivas,
            <br />
            in sync.
          </h1>
          <p>
            Reserve your Slot, follow the live queue and review your Evaluation.
          </p>
        </div>
        <div className="flow">
          {["Book a Slot", "Check in", "View marks"].map((v, i) => (
            <div key={v}>
              <b>0{i + 1}</b>
              {v}
            </div>
          ))}
        </div>
      </aside>
      <section className="my-auto">
        <small>Evaluation portal</small>
        <h2>{register ? "Create student account" : "Welcome back"}</h2>
        <p>
          {register
            ? "Staff accounts are issued separately."
            : message || "Sign in with your VivaFlow account."}
        </p>
        <Form run={submit} label={register ? "Create account" : "Sign in →"}>
          {register && (
            <>
              <Field name="full_name" maxLength={200} />
              <Field
                name="registration_number"
                placeholder="FA24-BCS-047"
                maxLength={64}
              />
            </>
          )}
          <Field name="email" type="email" autoComplete="email" />
          <Field
            name="password"
            type="password"
            minLength={register ? 8 : 1}
            maxLength={register ? 72 : undefined}
            autoComplete={register ? "new-password" : "current-password"}
            placeholder={register ? "At least 8 characters" : ""}
          />
        </Form>
        <Link to={register ? "/login" : "/register"}>
          {register ? "Back to sign in" : "Register as a student"}
        </Link>
      </section>
    </main>
  );
}

function Home({ user, base }) {
  const [offset, setOffset] = useState(0);
  const { data, notice, refresh } = useRead(
    "/sessions?limit=12&offset=" + offset,
  );
  const navigate = useNavigate();
  const student = user.role === "student";
  let saved = {};
  try {
    const parsed = JSON.parse(
      localStorage.getItem("vf.slots." + user.id) || "{}",
    );
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed))
      saved = parsed;
  } catch {
    saved = {};
  }
  return (
    <>
      <div className="row">
        <div>
          <small>{roles[user.role]} workspace</small>
          <h1>
            {student ? "Open" : user.role === "ta" ? "Assigned" : "My"}{" "}
            Evaluation Sessions
          </h1>
        </div>
        <button className="light" onClick={refresh}>
          Refresh
        </button>
      </div>
      {student && (
        <section>
          <h2>My Slots</h2>
          {Object.entries(saved).map(([id, title]) => (
            <Link className="block" key={id} to={base + "/" + id}>
              {title} · #{id} →
            </Link>
          ))}
          <p>For a live queue or marks, enter your Evaluation Session ID.</p>
          <Form
            label="Find my Slot"
            run={({ id }) => navigate(base + "/" + id)}
          >
            <Field
              name="id"
              label="Evaluation Session ID"
              type="number"
              min="1"
            />
          </Form>
        </section>
      )}
      {user.role === "instructor" && (
        <details>
          <summary>＋ New Evaluation Session</summary>
          <Setup done={(s) => navigate(base + "/" + s.id)} />
        </details>
      )}
      {notice}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {data?.map((s) => (
          <Link className="card" key={s.id} to={base + "/" + s.id}>
            <div className="row">
              <small>
                {s.course_code} · #{s.id}
              </small>
              <Status value={s.status} />
            </div>
            <h2>{s.title}</h2>
            <p>
              {date(s.start_time)} · {s.slot_duration_mins} min per Slot
            </p>
            <div className="row">
              <span>{s.lanes.length} Lanes</span>View →
            </div>
          </Link>
        ))}
      </div>
      {data?.length === 0 && (
        <section>No Evaluation Sessions on this page.</section>
      )}
      <div className="row">
        {offset > 0 && (
          <button onClick={() => setOffset(offset - 12)}>Previous</button>
        )}
        {data?.length === 12 && (
          <button onClick={() => setOffset(offset + 12)}>Next</button>
        )}
      </div>
    </>
  );
}

function Detail({ user, base }) {
  const { id } = useParams();
  if (!/^[1-9]\d*$/.test(id)) return <Navigate to={base} replace />;
  const Page = user.role === "student" ? Student : Staff;
  return (
    <>
      <Link to={base}>← Evaluation Sessions</Link>
      <Page key={id} user={user} path={"/sessions/" + id} id={id} />
    </>
  );
}

function App() {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(!!sessionStorage.getItem("vf.token"));
  const [loadError, setLoadError] = useState("");
  const [message, setMessage] = useState("");
  const navigate = useNavigate();
  function logout(reason = "") {
    sessionStorage.removeItem("vf.token");
    setUser(null);
    setLoading(false);
    setLoadError("");
    setMessage(reason);
    navigate("/login", { replace: true });
  }
  async function profile() {
    const me = await api("/auth/me");
    if (!me || typeof me !== "object" || !Object.hasOwn(roles, me.role))
      throw Object.assign(Error("Unknown account role."), {
        code: "unknown_role",
      });
    setUser(me);
    setMessage("");
    setLoadError("");
  }
  useEffect(() => {
    const expired = () => logout("Your sign-in expired. Please sign in again.");
    window.addEventListener("expired", expired);
    return () => window.removeEventListener("expired", expired);
  }, []);
  useEffect(() => {
    if (!loading) return;
    let cancelled = false;
    profile()
      .then(() => {
        if (!cancelled) setLoading(false);
      })
      .catch((e) => {
        if (cancelled) return;
        setLoading(false);
        if (isAuthFailure(e)) {
          logout("Your sign-in expired. Please sign in again.");
        } else {
          // Network/server failures and other non-auth issues keep the token
          // so the user can retry loading their account without signing out.
          setUser(null);
          setLoadError(e?.message || "Cannot load your account.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [loading]);
  async function login(data) {
    const { access_token } = await api("/auth/login", "POST", data);
    sessionStorage.setItem("vf.token", access_token);
    try {
      await profile();
    } catch (e) {
      if (sessionStorage.getItem("vf.token") === access_token)
        sessionStorage.removeItem("vf.token");
      setUser(null);
      throw e;
    }
  }
  if (loading) return <main>Checking your account…</main>;
  if (!user && loadError)
    return (
      <main>
        <p role="alert">{loadError}</p>
        <button
          onClick={() => {
            setLoadError("");
            setLoading(true);
          }}
        >
          Retry
        </button>
      </main>
    );
  if (!user)
    return (
      <Routes>
        <Route
          path="/login"
          element={
            <Auth
              key="login"
              login={login}
              message={
                message ||
                (history.state?.usr?.created
                  ? "Account created. Sign in to continue."
                  : "")
              }
            />
          }
        />
        <Route path="/register" element={<Auth key="register" register />} />
        <Route path="*" element={<Navigate replace to="/login" />} />
      </Routes>
    );
  const base = "/" + user.role;
  return (
    <>
      <header>
        <nav>
          {brand}
          <NavLink end to={base}>
            Evaluation Sessions
          </NavLink>
          <NavLink to={base + "/profile"}>{user.full_name}</NavLink>
          <button className="light" onClick={() => logout()}>
            Sign out
          </button>
        </nav>
      </header>
      <main>
        <Routes>
          <Route path={base} element={<Home user={user} base={base} />} />
          <Route
            path={base + "/profile"}
            element={
              <section>
                <small>
                  {roles[user.role]} · User ID {user.id}
                </small>
                <h1>{user.full_name}</h1>
                <p>
                  {user.registration_number} · {user.email}
                </p>
              </section>
            }
          />
          <Route
            path={base + "/:id"}
            element={<Detail user={user} base={base} />}
          />
          <Route path="*" element={<Navigate replace to={base} />} />
        </Routes>
      </main>
    </>
  );
}
createRoot(document.getElementById("root")).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
);
