#ifndef CHECKPOINT363_STEP_HPP
#define CHECKPOINT363_STEP_HPP

template <typename Stale, typename Checkpoint, typename Stage, typename Ticket>
inline bool step363(Stale&& stale, Checkpoint&& checkpoint,
                    Stage&& stage, Ticket&& ticket)
{
    if (stale()) {
        return false;
    }

    if (checkpoint) {
        checkpoint(stage, ticket);
        return !stale();
    }

    return true;
}

#endif
