using System;

namespace Sim.Core
{
    /// <summary>
    /// Commits the result of a completed feed yard vote to the run's irreversible fork (R28).
    /// </summary>
    public static class FeedYardVoteCommit
    {
        private const string ForkId = "fork.m3.feed_yard";

        /// <summary>
        /// Returns true only when the passed vote locks its chosen branch for the first time.
        /// </summary>
        public static bool TryCommit(IrreversibleForkState fork, VoteSnapshot vote)
        {
            if (fork == null) throw new ArgumentNullException(nameof(fork));

            if (fork.ForkId != ForkId || vote.Status != VoteStatus.Passed ||
                vote.Proposal.Category != VoteCategory.IrreversibleFork)
            {
                return false;
            }

            return vote.Proposal.TargetId switch
            {
                ForkId + ":service" => fork.TryLockBranch("service"),
                ForkId + ":yard" => fork.TryLockBranch("yard"),
                _ => false
            };
        }
    }
}
