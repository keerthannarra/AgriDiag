import { useState } from 'react';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { getFriendlyErrorMessage } from '../services/errors';
import { ROLES, getDashboardPath } from '../services/roles';
import './Auth.css';

export default function SelectRole() {
  const { user, selectRole, logout } = useAuth();
  const navigate = useNavigate();
  const [selectedRole, setSelectedRole] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  if (user?.role) {
    return <Navigate to={getDashboardPath(user.role)} replace />;
  }

  const handleSubmit = async event => {
    event.preventDefault();
    if (!selectedRole) {
      setError('Please choose your role to continue.');
      return;
    }
    if (loading) return;

    setError('');
    setLoading(true);
    try {
      const updatedUser = await selectRole(selectedRole);
      navigate(getDashboardPath(updatedUser.role), { replace: true });
    } catch (requestError) {
      setError(getFriendlyErrorMessage(requestError, 'register'));
    } finally {
      setLoading(false);
    }
  };

  const handleCancel = async () => {
    await logout();
    navigate('/login', { replace: true });
  };

  return (
    <div className="auth-page auth-page--register">
      <section className="auth-visual" aria-label="AgriDiag plant health">
        <img
          className="auth-visual-image"
          src="https://images.unsplash.com/photo-1497250681960-ef046c08a56e?auto=format&fit=crop&w=1400&q=85"
          alt="Sunlight falling across healthy green leaves"
        />
        <div className="auth-visual-shade" />
        <Link to="/" className="auth-brand" aria-label="AgriDiag home">
          <span className="auth-brand-mark" aria-hidden="true">✿</span>
          <span>Agri<span>Diag</span></span>
        </Link>
        <div className="auth-visual-copy">
          <span className="auth-eyebrow">ONE LAST STEP</span>
          <h1>Tailor your workspace.</h1>
          <p>Choose the role that best matches how you work with plants and crop health.</p>
        </div>
        <span className="auth-visual-caption">AGRICULTURE / OBSERVATION / CARE</span>
      </section>

      <section className="auth-form-side">
        <div className="auth-form-card auth-form-card--register">
          <div className="auth-form-heading">
            <span className="auth-eyebrow">COMPLETE YOUR PROFILE</span>
            <h2>Select your role</h2>
            <p>
              Welcome{user?.name ? `, ${user.name}` : ''}. Choose your AgriDiag role to open your dashboard.
            </p>
          </div>

          {error && (
            <div className="auth-error" role="alert">
              <span aria-hidden="true">!</span>
              <p>{error}</p>
            </div>
          )}

          <form onSubmit={handleSubmit}>
            <fieldset className="auth-role-fieldset">
              <legend>Which best describes you?</legend>
              <div className="auth-role-grid">
                {ROLES.map(role => (
                  <button
                    key={role.value}
                    type="button"
                    className={`auth-role-card ${selectedRole === role.value ? 'is-selected' : ''}`}
                    onClick={() => {
                      setSelectedRole(role.value);
                      if (error) setError('');
                    }}
                    aria-pressed={selectedRole === role.value}
                  >
                    <span className="auth-role-mark" aria-hidden="true">{role.mark}</span>
                    <span className="auth-role-copy">
                      <strong>{role.label}</strong>
                      <small>{role.desc}</small>
                    </span>
                    <span className="auth-role-check" aria-hidden="true" />
                  </button>
                ))}
              </div>
            </fieldset>

            <button
              type="submit"
              className="btn btn-primary auth-submit"
              disabled={loading || !selectedRole}
              id="select-role-submit"
            >
              {loading ? <><span className="spinner spinner-sm" /> Saving role…</> : 'Continue to dashboard'}
            </button>
          </form>

          <p className="auth-switch">
            Wrong Google account?{' '}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={handleCancel}
              disabled={loading}
            >
              Sign out
            </button>
          </p>
        </div>
      </section>
    </div>
  );
}
