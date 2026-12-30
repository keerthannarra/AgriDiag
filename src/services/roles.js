export const ROLES = [
  {
    value: 'FARMER',
    label: 'Farmer',
    mark: 'F',
    desc: 'Identify and treat plant diseases on your farm.',
  },
  {
    value: 'SCIENTIST',
    label: 'Agricultural Scientist',
    mark: 'S',
    desc: 'Research diseases and analyze agricultural data.',
  },
  {
    value: 'AGRICULTURIST',
    label: 'Agriculturist',
    mark: 'A',
    desc: 'Provide expert recommendations and consultations.',
  },
];

const DASHBOARD_PATHS = {
  FARMER: '/dashboard/farmer',
  AGRICULTURIST: '/dashboard/agriculturist',
  SCIENTIST: '/dashboard/scientist',
};

export function getDashboardPath(role) {
  if (!role) return '/select-role';
  return DASHBOARD_PATHS[role] || '/select-role';
}
