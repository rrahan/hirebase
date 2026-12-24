import {
	Accordion,
	AccordionContent,
	AccordionItem,
	AccordionTrigger,
} from "@/components/ui/accordion";
import { PlusIcon } from "lucide-react";
import Link from "next/link";
import { FAQPageSchema } from "@/components/structured-data";

export function FaqsSection() {
	const schemaFaqs = faqs.map((faq) => ({
		question: faq.title,
		answer: faq.content,
	}));

	return (
		<>
			<FAQPageSchema faqs={schemaFaqs} />

			<div className="sr-only" aria-hidden="true">
				<h1>Frequently Asked Questions - hirebase</h1>
				{faqs.map((faq) => (
					<article key={faq.id}>
						<h2>{faq.title}</h2>
						<p>{faq.content}</p>
					</article>
				))}
			</div>

			<section className="mx-auto grid min-h-screen w-full max-w-5xl grid-cols-1 md:grid-cols-2 lg:border-x">
				<div className="px-4 pt-12 pb-6">
					<div className="space-y-5">
						<h2 className="text-balance font-bold text-4xl md:text-6xl lg:font-black">
							Frequently Asked Questions
						</h2>
						<p className="text-muted-foreground">
							How hirebase indexes public employer career boards, handles closures, and redirects candidates to the source.
						</p>
						<p className="text-muted-foreground">
							{"Can't find what you're looking for? "}
							<Link className="text-primary hover:underline" href="/contact">
								Contact Us
							</Link>
						</p>
					</div>
				</div>
				<div className="relative place-content-center">
					<div
						aria-hidden="true"
						className="pointer-events-none absolute inset-y-0 left-3 h-full w-px bg-border"
					/>

					<Accordion collapsible type="single">
						{faqs.map((item) => (
							<AccordionItem
								className="group relative border-b pl-5 first:border-t last:border-b"
								key={item.id}
								value={item.id}
							>
								<PlusIcon
									aria-hidden="true"
									className="-bottom-[5.5px] -translate-x-1/2 pointer-events-none absolute left-[12.5px] size-2.5 text-muted-foreground group-last:hidden"
								/>

								<AccordionTrigger className="px-4 py-4 text-[15px] leading-6 hover:no-underline">
									{item.title}
								</AccordionTrigger>

								<AccordionContent className="px-4 pb-4 text-muted-foreground">
									{item.content}
								</AccordionContent>
							</AccordionItem>
						))}
					</Accordion>
				</div>
			</section>
		</>
	);
}

const faqs = [
	{
		id: "item-1",
		title: "Where do these job listings come from?",
		content:
			"Listings are indexed directly from public employer career portals (starting with Workday boards). Every card links straight to the employer's original application URL.",
	},
	{
		id: "item-2",
		title: "Why don't you show full job descriptions?",
		content:
			"hirebase is intentionally metadata-only. We store title, company, location, country, work mode, employment type, requisition ID, and tags, then redirect you to the official posting for the authoritative description and application form.",
	},
	{
		id: "item-3",
		title: "How do you handle closed or removed jobs?",
		content:
			"Background verification sweeps re-scan each board and require two consecutive misses before marking a role closed so transient pagination shifts never hide active postings.",
	},
	{
		id: "item-4",
		title: "How fast do newly posted jobs appear?",
		content:
			"Each board is scheduled by its observed posting rate using adaptive polling within respectful per-cluster rate limits. High-velocity boards refresh much more often than quiet boards.",
	},
	{
		id: "item-5",
		title: "How are duplicate requisitions handled?",
		content:
			"When an employer lists the same requisition ID across multiple regional or brand boards under one tenant, search results collapse duplicates into a single row with a count badge.",
	},
	{
		id: "item-6",
		title: "Can an employer request removal of their career board?",
		content:
			"Yes. Email hello@hirebase.xyz with your company domain or career board URL and we will delist your board and stop polling it promptly.",
	},
	{
		id: "item-7",
		title: "Is hirebase free to use?",
		content:
			"Yes, completely free for job seekers with no account required, no resume harvesting, and an RSS feed for monitoring new roles.",
	},
];
