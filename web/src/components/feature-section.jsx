import { GridPattern } from "@/components/ui/grid-pattern";
import { cn } from "@/lib/utils";
import { ZapIcon } from "./ui/zap";
import { ShieldCheckIcon } from "./ui/shield-check";
import { LockIcon } from "./ui/lock";
import { SlidersHorizontalIcon } from "./ui/sliders-horizontal";
import { BanIcon } from "./ui/ban";
import { CheckIcon } from "./ui/check";

export function FeatureSection() {
	return (
		<div className="mx-auto w-full max-w-5xl space-y-8 px-4">
			<div className="mx-auto max-w-3xl text-center">
				<h2 className="text-balance font-medium text-2xl md:text-4xl lg:text-5xl">
					Direct. Lightweight. Verified.
				</h2>
				<p className="mt-4 text-balance text-muted-foreground text-sm md:text-base">
					A metadata-first index built to get you straight to the real posting.
				</p>
			</div>
			<div className="overflow-hidden rounded-sm border">
				<div className="grid grid-cols-1 gap-px bg-border sm:grid-cols-2 md:grid-cols-3">
					{features.map((feature) => (
						<FeatureCard feature={feature} key={feature.title} />
					))}
				</div>
			</div>
		</div>
	);
}

export function FeatureCard({ feature, className, ...props }) {
	return (
		<div className={cn("relative overflow-hidden bg-background p-6", className)} {...props}>
			<div className="-mt-2 -ml-20 mask-[radial-gradient(farthest-side_at_top,white,transparent)] pointer-events-none absolute top-0 left-1/2 size-full">
				<GridPattern
					className="absolute inset-0 size-full stroke-foreground/20"
					height={40}
					width={40}
					x={5}
				/>
			</div>
			<feature.icon aria-hidden className="size-6 text-foreground/75" strokeWidth={1} />
			<h3 className="mt-10 text-sm md:text-base">{feature.title}</h3>
			<p className="relative z-20 mt-2 font-light text-muted-foreground text-xs">
				{feature.description}
			</p>
		</div>
	);
}

const features = [
	{
		title: "Zero Middlemen",
		icon: BanIcon,
		description: "Every card redirects straight to the official employer career portal. No staffing spam.",
	},
	{
		title: "Two-Strike Closure Checks",
		icon: ShieldCheckIcon,
		description: "Background sweeps prune closed roles after two consecutive misses so dead links disappear fast.",
	},
	{
		title: "Metadata Only",
		icon: LockIcon,
		description: "No bloated scraped descriptions and no account required to search or apply.",
	},
	{
		title: "Velocity-Aware Polling",
		icon: ZapIcon,
		description: "Active boards are polled more frequently based on observed posting rates, respecting cluster limits.",
	},
	{
		title: "Fast Edge Filters",
		icon: SlidersHorizontalIcon,
		description: "Filter globally by country, remote mode, role tag, job type, company, and posting window.",
	},
	{
		title: "Multi-ATS Ready",
		icon: CheckIcon,
		description: "Workday boards are live first, with a connector architecture ready for additional public ATS APIs.",
	},
];
