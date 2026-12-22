import { Badge } from "./badge";
import { BreadcrumbLink } from "./breadcrumb";

export default function Case() {
  return (
    <nav>
      <BreadcrumbLink render={<a href="/docs" />}>Docs</BreadcrumbLink>
      <Badge render={(props) => <a {...props} href="/pricing" />}>See pricing</Badge>
    </nav>
  );
}
