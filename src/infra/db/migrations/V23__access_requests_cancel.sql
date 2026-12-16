-- Cancelling an approved data access request (RFC-010): the new status, and what the approval did to the service principal.

alter type access_request_status add value if not exists 'cancelled';

alter table public.access_requests
    -- true once this request's approval is about to create its service principal or reactivate an inactive one (set before the change); a cancel
    -- deactivates only a principal the bot made for some request for that email.
    -- false also for every request approved before this migration (unknown), which a cancel never touches.
    add column if not exists service_principal_provisioned boolean not null default false,
    add column if not exists cancelled_by text,
    add column if not exists cancelled_at timestamp with time zone;
