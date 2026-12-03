export const DIAMOND_ORIGINS = [
  { value: "natural", label: "Natural Diamond" },
  { value: "lab_grown", label: "Lab-Grown Diamond" },
];

export const DIAMOND_SHAPES = [
  { value: "round", label: "Round" },
  { value: "princess", label: "Princess" },
  { value: "emerald", label: "Emerald" },
  { value: "asscher", label: "Asscher" },
  { value: "oval", label: "Oval" },
  { value: "marquise", label: "Marquise" },
  { value: "pear", label: "Pear" },
  { value: "radiant", label: "Radiant" },
  { value: "cushion", label: "Cushion" },
  { value: "heart", label: "Heart" },
];

export const DIAMOND_GRADES = [
  { value: "ideal", label: "Ideal" },
  { value: "excellent", label: "Excellent" },
  { value: "very_good", label: "Very Good" },
  { value: "good", label: "Good" },
  { value: "fair", label: "Fair" },
  { value: "poor", label: "Poor" },
];

export const DIAMOND_COLORS = [
  "D",
  "E",
  "F",
  "G",
  "H",
  "I",
  "J",
  "K",
  "L",
  "M",
  "FANCY",
];

export const DIAMOND_CLARITIES = [
  "FL",
  "IF",
  "VVS1",
  "VVS2",
  "VS1",
  "VS2",
  "SI1",
  "SI2",
  "I1",
  "I2",
];

export const DIAMOND_FLUORESCENCE = [
  { value: "none", label: "None" },
  { value: "faint", label: "Faint" },
  { value: "medium", label: "Medium" },
  { value: "strong", label: "Strong" },
  { value: "very_strong", label: "Very Strong" },
];

export const LAB_NAMES = ["GIA", "IGI", "HRD", "GCAL", "SGL", "AGS", "OTHER"];

export const LISTING_STATUS_OPTIONS = [
  { value: "", label: "All Statuses" },
  { value: "draft", label: "Draft" },
  { value: "pending", label: "Pending Review" },
  { value: "published", label: "Published" },
  { value: "rejected", label: "Rejected" },
  { value: "unavailable", label: "Unavailable" },
];

export function getListingStatusStyle(status) {
  const styles = {
    draft: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal",
    pending: "border-khushi-gold bg-khushi-ivory text-khushi-charcoal",
    published: "border-emerald-500 bg-emerald-50 text-emerald-900",
    rejected: "border-red-400 bg-red-50 text-red-900",
    unavailable: "border-amber-400 bg-amber-50 text-amber-900",
  };
  return styles[status] || styles.draft;
}

export function getListingStatusLabel(status) {
  if (status === "pending") return "Pending Review";
  if (!status) return "Unknown";
  return status.charAt(0).toUpperCase() + status.slice(1);
}

export const ENQUIRY_TYPE_OPTIONS = [
  { value: "price_quote", label: "Price Quote Request" },
  { value: "general_enquiry", label: "General Enquiry" },
  { value: "viewing_request", label: "Viewing Appointment" },
  { value: "bulk_parcel", label: "Bulk / Parcel Enquiry" },
];

export const ENQUIRY_STATUS_OPTIONS = [
  { value: "", label: "All Statuses" },
  { value: "open", label: "Open" },
  { value: "quoted", label: "Quoted" },
  { value: "accepted", label: "Accepted" },
  { value: "declined", label: "Declined" },
  { value: "expired", label: "Expired" },
  { value: "closed", label: "Closed" },
];

export function getEnquiryStatusStyle(status) {
  const styles = {
    open: "border-khushi-gold bg-khushi-ivory text-khushi-charcoal",
    quoted: "border-blue-400 bg-blue-50 text-blue-900",
    accepted: "border-emerald-500 bg-emerald-50 text-emerald-900",
    declined: "border-amber-400 bg-amber-50 text-amber-900",
    expired: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal/70",
    closed: "border-red-300 bg-red-50 text-red-900",
  };
  return styles[status] || styles.open;
}

export function getEnquiryStatusLabel(status) {
  if (!status) return "Unknown";
  return status.charAt(0).toUpperCase() + status.slice(1);
}

export function getQuotationStatusStyle(status) {
  const styles = {
    active: "border-blue-400 bg-blue-50 text-blue-900",
    accepted: "border-emerald-500 bg-emerald-50 text-emerald-900",
    superseded: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal/70",
    declined: "border-amber-400 bg-amber-50 text-amber-900",
    expired: "border-khushi-beige bg-khushi-ivory text-khushi-charcoal/70",
    cancelled: "border-red-300 bg-red-50 text-red-900",
  };
  return styles[status] || styles.superseded;
}
