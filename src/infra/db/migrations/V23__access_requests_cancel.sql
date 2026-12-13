-- Cancelling an approved data access request (RFC-010): the new status, and what the approval did to the service principal.

alter type access_request_status add value if not exists 'cancelled';

alter table public.access_requests
    -- true once this request's approval created its service principal or reactivated an inactive one; a cancel deactivates only such a principal.
    -- false also for every request approved before this migration (unknown), which a cancel never touches.
    add column if not exists service_principal_provisioned boolean not null default false,
    add column if not exists cancelled_by text,
    add column if not exists cancelled_at timestamp with time zone;
