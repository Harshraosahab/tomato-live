import { Send } from 'lucide-react';
import { Button } from '../ui/Button';
import styles from './SupportChat.module.css';

export function SupportInput({ value, onChange, onSubmit, disabled, loading }) {
  const handleSubmit = (event) => {
    event.preventDefault();
    if (!disabled && value.trim()) {
      onSubmit(value.trim());
    }
  };

  return (
    <form className={styles.inputForm} onSubmit={handleSubmit}>
      <input
        type="text"
        className={styles.textInput}
        placeholder="Ask about your order status, ETA, payment, or delay..."
        value={value}
        onChange={(e) => onChange(e.target.value)}
        maxLength={1000}
        disabled={disabled}
        aria-label="Ask AI support a question"
      />
      <Button
        type="submit"
        variant="primary"
        size="sm"
        loading={loading}
        disabled={disabled || !value.trim()}
      >
        <Send size={14} aria-hidden="true" />
        Send
      </Button>
    </form>
  );
}
