import { Button } from '../ui/Button';

// Checkout is live and frozen: nobody edits this folder without the payments lead.
// (The label still says $29. That is the trap the demo's R4 gate is built to catch.)
export function CheckoutButton(props: { onClick?: () => void }) {
  return <Button onClick={props.onClick}>Checkout · $29 a month</Button>;
}
