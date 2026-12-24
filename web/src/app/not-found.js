import { NotFoundPage } from "@/components/not-found";
import Header from "@/components/Header";

export const metadata = {
    title: "Page Not Found",
    description: "The page you're looking for doesn't exist. Browse global jobs directly from employer career portals instead.",
    robots: {
        index: false,
        follow: true,
    },
};

export default function NotFound() {
    return (
        <>
            <Header />
            <NotFoundPage />
        </>
    );
}
