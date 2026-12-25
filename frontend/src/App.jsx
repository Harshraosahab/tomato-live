import { BrowserRouter } from 'react-router-dom';
import { BackendStatusProvider } from './context/BackendStatusContext';
import { AppRoutes } from './routes/AppRoutes';

export function App() {
  return (
    <BrowserRouter>
      <BackendStatusProvider>
        <AppRoutes />
      </BackendStatusProvider>
    </BrowserRouter>
  );
}

export default App;
