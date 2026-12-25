import { useSearchParams } from 'react-router-dom';
import { SupportChat } from '../../components/support/SupportChat';

export function CustomerSupportView() {
  const [searchParams] = useSearchParams();
  const initialOrderId = searchParams.get('orderId') || '';
  return <SupportChat initialOrderId={initialOrderId} />;
}
