import { Navigate, Outlet } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { getDashboardPath } from '../services/roles';
import LoadingSpinner from './LoadingSpinner';

export default function PublicOnlyRoute() {
  const { user, authStatus, isAuthenticated } = useAuth();

  if (authStatus === 'loading') {
    return <LoadingSpinner fullPage />;
  }

  if (isAuthenticated) {
    return <Navigate to={getDashboardPath(user?.role)} replace />;
  }

  return <Outlet />;
}
